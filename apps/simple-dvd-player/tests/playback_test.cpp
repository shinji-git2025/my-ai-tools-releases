#include "playback.h"
#include "audio_output.h"
#include "dvd_source.h"
#include "subpicture.h"

#include <QCoreApplication>
#ifdef Q_OS_WIN
#include <QAudioDevice>
#include <QAudioSink>
#include <QIODevice>
#include <QMediaDevices>
#include <array>
#endif
#include <QTemporaryDir>
#include <chrono>
#include <condition_variable>
#include <iostream>
#include <mutex>
#include <thread>

using namespace std::chrono_literals;

namespace {
bool expect(bool condition, const char *message)
{
    if (!condition)
        std::cerr << message << '\n';
    return condition;
}

bool unit()
{
    if (!expect(mayWriteAudio(QAudio::NoError) &&
                mayWriteAudio(QAudio::UnderrunError) &&
                !mayWriteAudio(QAudio::OpenError) &&
                !mayWriteAudio(QAudio::IOError) &&
                !mayWriteAudio(QAudio::FatalError), "Audio write error handling is incorrect"))
        return false;

    if (!expect(dvdDriveRoot(QStringLiteral("d:")) == QStringLiteral("D:/") &&
                dvdDriveRoot(QStringLiteral("D:/")) == QStringLiteral("D:/") &&
                dvdDriveRoot(QStringLiteral("//./d:")) == QStringLiteral("D:/") &&
                dvdDriveRoot(QStringLiteral("D:/DVD")).isEmpty(), "Drive path normalization failed"))
        return false;
    const auto packet = QByteArray::fromHex(
        "001e0006 5500 00000006 01 031000 04ffff 05000001000000 0600040005 ff");
    const auto pictures = decodeSubpicture(packet);
    if (!expect(pictures.size() == 1, "SPU decoding failed"))
        return false;
    const auto &picture = pictures.front();
    DvdClut clut{};
    clut[0] = 0x108080;
    clut[1] = 0xeb8080;
    const auto image = renderSubpicture(picture, clut, {QRect(0, 0, 1, 1), 0x0010, 0x00f0});
    return expect(qRed(image.pixel(0, 0)) > 240 && qRed(image.pixel(1, 0)) < 15,
                  "SPU clipping or palette is wrong") &&
           expect(decodeSubpicture(packet.chopped(1)).empty(), "Truncated SPU was accepted");
}

#ifdef Q_OS_WIN
int audioRecovery()
{
    QAudioFormat format;
    format.setSampleRate(48000);
    format.setChannelCount(2);
    format.setSampleFormat(QAudioFormat::Int16);
    const auto device = QMediaDevices::defaultAudioOutput();
    if (device.isNull() || !device.isFormatSupported(format)) {
        std::cerr << "No usable Windows audio output; skipping live sink test\n";
        return 77;
    }

    QAudioSink sink(device, format);
    QIODevice *output = sink.start();
    if (!expect(output != nullptr, "Could not start Windows audio output"))
        return 1;

    std::array<qint16, 480 * 2> tone{};
    for (size_t sample = 0; sample < tone.size(); ++sample)
        tone[sample] = (sample / 2) % 96 < 48 ? 1200 : -1200;
    const auto writeTone = [&] {
        return mayWriteAudio(sink.error()) &&
               output->write(reinterpret_cast<const char *>(tone.data()), sizeof(tone)) > 0;
    };
    if (!expect(writeTone(), "The first test tone was not accepted"))
        return 1;
    const auto deadline = std::chrono::steady_clock::now() + 3s;
    while (sink.error() == QAudio::NoError && std::chrono::steady_clock::now() < deadline) {
        QCoreApplication::processEvents();
        std::this_thread::sleep_for(5ms);
    }
    if (!expect(sink.error() == QAudio::UnderrunError, "Windows audio did not report an empty buffer"))
        return 1;
    return expect(writeTone() && sink.error() == QAudio::NoError &&
                  sink.state() == QAudio::ActiveState, "Windows audio did not recover after the gap")
        ? 0 : 1;
}
#endif

struct Observed {
    template <class Condition>
    bool until(Condition condition, const char *message)
    {
        std::unique_lock lock(mutex);
        return expect(changed.wait_for(lock, 4s, condition), message);
    }

    QRgb pixel() const
    {
        if (frame.video.isNull())
            return 0;
        return frame.video.pixel(frame.video.width() / 2, frame.video.height() / 2);
    }

    QRgb overlay(QPoint point) const
    {
        return frame.overlayArea.contains(point) && !frame.overlay.isNull()
            ? frame.overlay.pixel(point - frame.overlayArea.topLeft()) : 0;
    }

    bool highlighted(QPoint p) const
    {
        const auto rgb = overlay(p);
        return qRed(rgb) > 160 && qGreen(rgb) > 160 && qBlue(rgb) < 100;
    }

    std::mutex mutex;
    std::condition_variable changed;
    Presentation frame;
    QString message;
    unsigned frames = 0;
    unsigned audioFrames = 0;
    int audioChannels = 0;
};

bool integration(const QString &path, bool silentMenu)
{
    const QPoint first(120, 140);
    const QPoint second(120, 240);
    Observed observed;
    Playback playback({
        [&](Presentation frame) {
            std::lock_guard lock(observed.mutex);
            observed.frame = std::move(frame);
            ++observed.frames;
            observed.changed.notify_all();
        },
        [&](QString message) {
            std::lock_guard lock(observed.mutex);
            observed.message = std::move(message);
            observed.changed.notify_all();
        },
        [&](int samples, int channels) {
            std::lock_guard lock(observed.mutex);
            if (samples > 0) {
                ++observed.audioFrames;
                observed.audioChannels = channels;
                observed.changed.notify_all();
            }
        }
    }, qEnvironmentVariableIsSet("DVD_TEST_AUDIO"));
    auto top = [&] { return observed.highlighted(first) && !observed.highlighted(second); };
    auto bottom = [&] { return observed.highlighted(second) && !observed.highlighted(first); };
    auto red = [&] { const auto c = observed.pixel(); return qRed(c) > 150 && qGreen(c) < 80; };
    auto blue = [&] { const auto c = observed.pixel(); return qBlue(c) > 150 && qRed(c) < 80; };
    auto yellow = [&] { const auto c = observed.pixel(); return qRed(c) > 150 && qGreen(c) > 150 &&
                                                               qBlue(c) < 80; };
    QTemporaryDir invalid;
    playback.open(invalid.path());
    if (!observed.until([&] { return observed.message.contains(QStringLiteral("有効な")); },
                        "Invalid DVD did not report an error"))
        return false;
    playback.open(path);
    if (!observed.until(top, "Initial menu highlight was not shown"))
        return false;
    // Let the menu video finish. Navigation must continue to work in the indefinite still.
    std::this_thread::sleep_for(750ms);
    playback.command(Action::Down);
    if (!observed.until(bottom, "Arrow key did not move highlight"))
        return false;
    playback.command(Action::Hover, first);
    if (!observed.until(top, "Mouse hover did not move highlight"))
        return false;
    unsigned beforeTitleAudio;
    {
        std::lock_guard lock(observed.mutex);
        beforeTitleAudio = observed.audioFrames;
        if (silentMenu && !expect(beforeTitleAudio == 0, "Silent menu produced audio frames"))
            return false;
    }
    playback.command(Action::Activate);
    if (!observed.until(red, "Keyboard activation did not play title one") ||
        !observed.until([&] {
            return observed.audioFrames > beforeTitleAudio && (!silentMenu || observed.audioChannels == 2);
        }, "No audio decoded for title one"))
        return false;
    playback.command(Action::Pause);
    if (!observed.until([&] { return observed.message == QStringLiteral("一時停止"); },
                        "Pause was not reported"))
        return false;
    unsigned pausedFrames;
    {
        std::lock_guard lock(observed.mutex);
        pausedFrames = observed.frames;
    }
    std::this_thread::sleep_for(125ms);
    {
        std::lock_guard lock(observed.mutex);
        if (!expect(observed.frames == pausedFrames, "Video advanced during pause"))
            return false;
    }
    playback.command(Action::Pause);
    if (!observed.until([&] { return observed.frames > pausedFrames; }, "Resume failed"))
        return false;
    playback.command(Action::Next);
    if (!observed.until(yellow, "Next chapter did not play"))
        return false;
    playback.command(Action::Previous);
    if (!observed.until(red, "Previous chapter did not play"))
        return false;
    playback.command(Action::Menu);
    if (!observed.until(top, "Root menu did not return"))
        return false;
    playback.command(Action::Click, second);
    if (!observed.until(blue, "Click did not play title two"))
        return false;
    playback.command(Action::Menu);
    if (!observed.until([&] { return top() || bottom(); }, "Root menu did not reopen"))
        return false;
    playback.command(Action::Stop);
    if (!observed.until([&] { return observed.message == QStringLiteral("停止") &&
                                    observed.frame.video.isNull(); }, "Stop failed in a still menu"))
        return false;
    playback.open(path);
    return observed.until(top, "DVD could not be reopened");
}
}

int main(int argc, char **argv)
{
    QCoreApplication application(argc, argv);
    const auto args = application.arguments();
#ifdef Q_OS_WIN
    if (args.size() == 2 && args.at(1) == QStringLiteral("--audio-recovery"))
        return audioRecovery();
#endif
    const bool silentMenu = args.size() == 3 && args.at(2) == QStringLiteral("--silent-menu");
    return (args.size() == 2 || silentMenu ? integration(args.at(1), silentMenu) : unit()) ? 0 : 1;
}
