#include "playback.h"
#include "audio_output.h"
#include "subpicture.h"
#include "dvd_source.h"

#include <QAudioSink>
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QMediaDevices>
#include <QThread>

extern "C" {
#include <dvdnav/dvdnav.h>
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/mathematics.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>
}

#include <algorithm>
#include <array>
#include <condition_variable>
#include <cstddef>
#include <cstring>
#include <deque>
#include <mutex>
#include <optional>
#include <utility>

// libdvdread reads these IFO records directly from the disc.
static_assert(sizeof(title_info_t) == 12);
static_assert(sizeof(cell_playback_t) == 24);
static_assert(sizeof(multichannel_ext_t) == 24);
static_assert(offsetof(pgci_srp_t, pgc) == PGCI_SRP_SIZE);

namespace {
struct Command {
    Action action = Action::Stop;
    QPoint position;
    QString path;
};

struct DecoderDeleter {
    void operator()(AVCodecContext *context) const { avcodec_free_context(&context); }
};
using Decoder = std::unique_ptr<AVCodecContext, DecoderDeleter>;

Decoder decoder(const AVCodecParameters *parameters)
{
    const AVCodec *codec = avcodec_find_decoder(parameters->codec_id);
    if (!codec)
        return {};
    Decoder context(avcodec_alloc_context3(codec));
    if (!context || avcodec_parameters_to_context(context.get(), parameters) < 0 ||
        avcodec_open2(context.get(), codec, nullptr) < 0)
        return {};
    return context;
}

struct Input {
    AVFormatContext *format = nullptr;
    AVIOContext *io = nullptr;
    ~Input()
    {
        avformat_close_input(&format);
        if (io)
            av_freep(&io->buffer);
        avio_context_free(&io);
    }

    bool open(void *owner, int (*read)(void *, uint8_t *, int))
    {
        auto *buffer = static_cast<uint8_t *>(av_malloc(2048));
        if (!buffer)
            return false;
        io = avio_alloc_context(buffer, 2048, 0, owner, read, nullptr, nullptr);
        if (!io) {
            av_free(buffer);
            return false;
        }
        io->seekable = 0;
        format = avformat_alloc_context();
        if (!format)
            return false;
        format->pb = io;
        format->flags |= AVFMT_FLAG_CUSTOM_IO;
        return avformat_open_input(&format, nullptr, av_find_input_format("mpeg"), nullptr) >= 0;
    }
};

enum class Boundary { None, Jump, Wait, Still, End, Error };
constexpr int sampleRate = 48000;
constexpr int audioBytesPerMs = sampleRate * 4 / 1000;
}

struct Playback::State {
    explicit State(PlaybackCallbacks callbacks, bool audioEnabled)
        : callbacks(std::move(callbacks)), audioEnabled(audioEnabled)
    {
        worker.reset(QThread::create([this] { run(); }));
        worker->start();
    }

    ~State()
    {
        {
            std::lock_guard lock(mutex);
            shutdown = true;
            queue.clear();
        }
        changed.notify_one();
        worker->wait();
    }

    void post(Command command)
    {
        {
            std::lock_guard lock(mutex);
            if (command.action == Action::Hover && !queue.empty() && queue.back().action == Action::Hover)
                queue.back().position = command.position;
            else
                queue.push_back(std::move(command));
        }
        changed.notify_one();
    }

    void run()
    {
        for (;;) {
            pump();
            if (quitting)
                return;
            if (!nextPath.isEmpty()) {
                QString path = std::exchange(nextPath, {});
                stopped = false;
                play(path);
                continue;
            }
            sleep(50);
        }
    }

    void sleep(int milliseconds)
    {
        std::unique_lock lock(mutex);
        changed.wait_for(lock, std::chrono::milliseconds(milliseconds),
                         [this] { return shutdown || !queue.empty(); });
    }

    void pump()
    {
        QCoreApplication::processEvents();
        std::deque<Command> pending;
        {
            std::lock_guard lock(mutex);
            quitting = shutdown;
            pending.swap(queue);
        }
        for (const auto &command : pending) {
            if (!command.path.isEmpty() || command.action == Action::Stop) {
                nextPath = command.path;
                stopped = true;
            } else if (nav && !stopped) {
                navigate(command);
            }
        }
    }

    void navigate(const Command &command)
    {
        const auto restrictions = dvdnav_get_restrictions(nav);
        const Action action = command.action;
        if (action == Action::Pause) {
            if (!paused && restrictions.pause_on)
                return;
            if (paused) {
                wallBase += wall.elapsed() - pauseAt;
                if (sink)
                    sink->resume();
            } else {
                pauseAt = wall.elapsed();
                if (sink)
                    sink->suspend();
            }
            paused = !paused;
            callbacks.status(paused ? QStringLiteral("一時停止") : QStringLiteral("再生中"));
            return;
        }
        if (action == Action::Menu || action == Action::Previous || action == Action::Next) {
            dvdnav_status_t result = DVDNAV_STATUS_ERR;
            if (action == Action::Menu && !restrictions.root_menu_call)
                result = dvdnav_menu_call(nav, DVD_MENU_Root);
            if (action == Action::Previous && !restrictions.prev_or_top_pg_search)
                result = dvdnav_prev_pg_search(nav);
            if (action == Action::Next && !restrictions.next_pg_search)
                result = dvdnav_next_pg_search(nav);
            if (result == DVDNAV_STATUS_OK)
                jump();
            else
                callbacks.status(action == Action::Menu ? QStringLiteral("ルートメニューを開けません")
                                                         : QStringLiteral("チャプターを移動できません"));
            return;
        }
        if (!menuPci || restrictions.button_select_or_activate)
            return;
        auto *pci = &*menuPci;
        const auto pos = command.position;
        dvdnav_status_t result = DVDNAV_STATUS_ERR;
        switch (action) {
        case Action::Up: result = dvdnav_upper_button_select(nav, pci); break;
        case Action::Down: result = dvdnav_lower_button_select(nav, pci); break;
        case Action::Left: result = dvdnav_left_button_select(nav, pci); break;
        case Action::Right: result = dvdnav_right_button_select(nav, pci); break;
        case Action::Activate: result = dvdnav_button_activate(nav, pci); break;
        case Action::Hover: result = dvdnav_mouse_select(nav, pci, pos.x(), pos.y()); break;
        case Action::Click: result = dvdnav_mouse_activate(nav, pci, pos.x(), pos.y()); break;
        default: break;
        }
        if (result == DVDNAV_STATUS_OK) {
            updateHighlight();
            // A button command (including an auto-action) may clear the still.
            // Read the next event to distinguish a hop from a selection in place.
            if (boundary == Boundary::Still && action != Action::Hover) {
                int32_t selected = 0;
                dvdnav_get_current_highlight(nav, &selected);
                const bool automatic = selected > 0 && selected <= pci->hli.hl_gi.btn_ns &&
                                       pci->hli.btnit[selected - 1].auto_action_mode;
                refreshStill = refreshStill || automatic || action == Action::Activate ||
                               action == Action::Click;
            }
        }
    }

    void jump()
    {
        boundary = Boundary::Jump;
        dropSegment = true;
        menuPci.reset();
    }

    void updateHighlight()
    {
        Highlight replacement;
        int32_t button = 0;
        dvdnav_highlight_area_t area{};
        if (menuPci && dvdnav_get_current_highlight(nav, &button) == DVDNAV_STATUS_OK &&
            button > 0 && dvdnav_get_highlight_area(&*menuPci, button, 0, &area) == DVDNAV_STATUS_OK) {
            replacement.area = QRect(QPoint(area.sx, area.sy), QPoint(area.ex, area.ey));
            replacement.colors = area.palette >> 16;
            replacement.opacity = area.palette & 0xffff;
        }
        if (highlight.area != replacement.area || highlight.colors != replacement.colors ||
            highlight.opacity != replacement.opacity) {
            highlight = replacement;
            present();
        }
    }

    bool interrupted() const
    {
        return quitting || stopped || dropSegment;
    }

    static int read(void *owner, uint8_t *buffer, int size)
    {
        return static_cast<State *>(owner)->readBlock(buffer, size);
    }

    int readBlock(uint8_t *buffer, int size)
    {
        while (boundary == Boundary::None) {
            pump();
            if (interrupted())
                return AVERROR_EXIT;
            if (blockOffset < blockSize) {
                const int count = std::min(size, blockSize - blockOffset);
                std::memcpy(buffer, block.data() + blockOffset, count);
                blockOffset += count;
                return count;
            }
            int32_t event = 0;
            int32_t length = 0;
            if (dvdnav_get_next_block(nav, block.data(), &event, &length) != DVDNAV_STATUS_OK) {
                boundary = Boundary::Error;
                break;
            }
            switch (event) {
            case DVDNAV_BLOCK_OK:
                blockOffset = 0;
                blockSize = length;
                break;
            case DVDNAV_NAV_PACKET: {
                const pci_t *pci = dvdnav_get_current_nav_pci(nav);
                if (pci) {
                    if (pci->hli.hl_gi.hli_ss && pci->hli.hl_gi.btn_ns)
                        menuPci = *pci;
                    else
                        menuPci.reset();
                    updateHighlight();
                    if (previousNavEnd && previousNavEnd != pci->pci_gi.vobu_s_ptm) {
                        boundary = Boundary::Jump;
                        dropSegment = true;
                    }
                    previousNavEnd = pci->pci_gi.vobu_e_ptm;
                }
                break;
            }
            case DVDNAV_HIGHLIGHT: updateHighlight(); break;
            case DVDNAV_VTS_CHANGE:
                menuPci.reset();
                previousNavEnd = 0;
                updateVideoMode();
                boundary = Boundary::Jump;
                break;
            case DVDNAV_HOP_CHANNEL:
                menuPci.reset();
                previousNavEnd = 0;
                boundary = Boundary::Jump;
                dropSegment = true;
                break;
            case DVDNAV_AUDIO_STREAM_CHANGE: {
                dvdnav_audio_stream_change_event_t audio{};
                std::memcpy(&audio, block.data(), sizeof(audio));
                audioStream = audio.physical;
                break;
            }
            case DVDNAV_SPU_STREAM_CHANGE: {
                dvdnav_spu_stream_change_event_t spu{};
                std::memcpy(&spu, block.data(), sizeof(spu));
                spuStream = spu.physical_wide;
                pictures.clear();
                spuBytes.clear();
                present();
                break;
            }
            case DVDNAV_SPU_CLUT_CHANGE:
                std::memcpy(clut.data(), block.data(), sizeof(clut));
                break;
            case DVDNAV_WAIT: boundary = Boundary::Wait; break;
            case DVDNAV_STILL_FRAME: {
                dvdnav_still_event_t still{};
                std::memcpy(&still, block.data(), sizeof(still));
                stillSeconds = still.length;
                boundary = Boundary::Still;
                break;
            }
            case DVDNAV_STOP: boundary = Boundary::End; break;
            default: break;
            }
        }
        return AVERROR_EOF;
    }

    void updateVideoMode()
    {
        uint32_t width = 0;
        uint32_t height = 0;
        if (dvdnav_get_video_resolution(nav, &width, &height) == DVDNAV_STATUS_OK)
            dvdSize = QSize(width, height);
        aspect = dvdnav_get_video_aspect(nav) == 3 ? 16.0 / 9.0 : 4.0 / 3.0;
    }

    void play(const QString &path)
    {
        const DvdSource source = resolveDvdSource(path);
        if (!source.error.isEmpty()) {
            callbacks.status(source.error);
            return;
        }

        dvdnav_t *handle = nullptr;
        if (dvdnav_open(&handle, source.path.constData()) != DVDNAV_STATUS_OK) {
            callbacks.status(QStringLiteral("DVD-Video を開けません"));
            return;
        }
        nav = handle;
        dvdnav_set_readahead_flag(nav, 0);
        callbacks.status(QStringLiteral("再生中"));
        wall.start();
        currentVideo = {};
        menuPci.reset();
        clut = {};
        previousNavEnd = 0;
        audioStream = -1;
        spuStream = -1;
        updateVideoMode();
        bool preserve = false;
        do {
            resetSegment(preserve);
            decodeSegment();
            if (!interrupted()) {
                if (boundary == Boundary::Still || boundary == Boundary::Wait || boundary == Boundary::End)
                    drainAudio();
                if (boundary == Boundary::Still && !interrupted())
                    holdStill();
                if (boundary == Boundary::Wait && !interrupted())
                    dvdnav_wait_skip(nav);
            }
            preserve = boundary == Boundary::Wait || boundary == Boundary::Still;
        } while (!quitting && !stopped && boundary != Boundary::End && boundary != Boundary::Error);

        resetAudio();
        dvdnav_close(nav);
        nav = nullptr;
        currentVideo = {};
        if (!quitting) {
            callbacks.frame({});
            if (boundary == Boundary::Error && !stopped)
                callbacks.status(QStringLiteral("DVD の読み取りまたは再生に失敗しました"));
            else
                callbacks.status(QStringLiteral("停止"));
        }
    }

    void resetSegment(bool preserve)
    {
        const bool clear = !preserve && (!currentVideo.isNull() || dropSegment);
        if (!preserve) {
            resetAudio();
            pictures.clear();
            spuBytes.clear();
            currentVideo = {};
            highlight = {};
            lastPts = 0;
            clockReady = false;
            paused = false;
        }
        if (clear) {
            callbacks.frame({});
            callbacks.status(QStringLiteral("再生中"));
        }
        blockOffset = blockSize = 0;
        dropSegment = false;
        boundary = Boundary::None;
    }

    void decodeSegment()
    {
        Input input;
        if (!input.open(this, read)) {
            if (boundary == Boundary::None && !interrupted())
                boundary = Boundary::Error;
            return;
        }
        auto packet = std::unique_ptr<AVPacket, void (*)(AVPacket *)>(
            av_packet_alloc(), [](AVPacket *p) { av_packet_free(&p); });
        auto frame = std::unique_ptr<AVFrame, void (*)(AVFrame *)>(
            av_frame_alloc(), [](AVFrame *f) { av_frame_free(&f); });
        if (!packet || !frame) {
            boundary = Boundary::Error;
            return;
        }
        Decoder video, audio;
        int videoIndex = -1;
        int audioIndex = -1;
        SwsContext *scale = nullptr;
        auto decode = [&](Decoder &codec, int index, AVPacket *data, bool isVideo) {
            if (!codec)
                return;
            // A single packet can produce multiple frames, including during a drain.
            if (avcodec_send_packet(codec.get(), data) < 0)
                return;
            while (!interrupted() && avcodec_receive_frame(codec.get(), frame.get()) == 0) {
                const auto timeBase = input.format->streams[index]->time_base;
                const int64_t pts = frame->best_effort_timestamp == AV_NOPTS_VALUE
                    ? lastPts : av_rescale_q(frame->best_effort_timestamp, timeBase, {1, 1000});
                if (isVideo)
                    showVideo(*frame, pts, scale);
                else {
                    if (callbacks.decodedAudio)
                        callbacks.decodedAudio(frame->nb_samples, frame->ch_layout.nb_channels);
                    if (audioEnabled)
                        writeAudio(*frame, pts);
                }
                av_frame_unref(frame.get());
            }
        };

        while (!interrupted()) {
            pump();
            while (paused && !interrupted()) {
                sleep(10);
                pump();
            }
            if (interrupted() || av_read_frame(input.format, packet.get()) < 0)
                break;
            if (interrupted())
                break;
            const int index = packet->stream_index;
            const AVStream *stream = input.format->streams[index];
            const auto type = stream->codecpar->codec_type;
            if (type == AVMEDIA_TYPE_VIDEO) {
                if (videoIndex != index) {
                    video = decoder(stream->codecpar);
                    videoIndex = index;
                }
                decode(video, index, packet.get(), true);
            } else if (type == AVMEDIA_TYPE_AUDIO && (audioEnabled || callbacks.decodedAudio) &&
                       (audioStream < 0 || (stream->id & 7) == audioStream)) {
                if (audioIndex != index) {
                    audio = decoder(stream->codecpar);
                    audioIndex = index;
                    resetAudio();
                }
                decode(audio, index, packet.get(), false);
            } else if (stream->codecpar->codec_id == AV_CODEC_ID_DVD_SUBTITLE &&
                       (spuStream < 0 || (stream->id & 31) == (spuStream & 31))) {
                readSpu(*packet, stream->time_base);
            }
            av_packet_unref(packet.get());
        }
        if (!interrupted()) {
            decode(video, videoIndex, nullptr, true);
            decode(audio, audioIndex, nullptr, false);
            if (boundary == Boundary::None)
                boundary = Boundary::Error;
        }
        sws_freeContext(scale);
    }

    void readSpu(const AVPacket &packet, AVRational timeBase)
    {
        if (spuBytes.isEmpty())
            spuPts = packet.pts == AV_NOPTS_VALUE ? lastPts : av_rescale_q(packet.pts, timeBase, {1, 1000});
        spuBytes.append(reinterpret_cast<const char *>(packet.data), packet.size);
        while (spuBytes.size() >= 2) {
            const int length = uchar(spuBytes[0]) * 256 + uchar(spuBytes[1]);
            if (length < 8) {
                spuBytes.clear();
                break;
            }
            if (length > spuBytes.size())
                break;
            for (auto &picture : decodeSubpicture(spuBytes.left(length)))
                pictures.push_back({std::move(picture), spuPts});
            spuBytes.remove(0, length);
        }
        if (boundary == Boundary::Still)
            present();
    }

    int64_t clock(int64_t pts)
    {
        if (!clockReady) {
            clockReady = true;
            wallBase = wall.elapsed() - pts;
        }
        const int64_t now = wall.elapsed();
        if (sink && audioWritten && sink->error() == QAudio::NoError) {
            const int64_t processed = sink->processedUSecs() / 1000;
            const int64_t submitted = audioWritten / audioBytesPerMs;
            const int64_t audioPts = audioStart + std::min(processed, submitted);
            if (processed + 1 < submitted) {
                wallBase = now - audioPts;
                return audioPts;
            }
        }
        return now - wallBase;
    }

    void showVideo(const AVFrame &frame, int64_t pts, SwsContext *&scale)
    {
        while (!interrupted()) {
            pump();
            if (!paused && clock(pts) >= pts)
                break;
            sleep(5);
        }
        if (interrupted())
            return;

        scale = sws_getCachedContext(scale, frame.width, frame.height,
            static_cast<AVPixelFormat>(frame.format), frame.width, frame.height,
            AV_PIX_FMT_BGRA, SWS_BILINEAR, nullptr, nullptr, nullptr);
        QImage image(frame.width, frame.height, QImage::Format_RGB32);
        if (!scale || image.isNull())
            return;
        uint8_t *destination[] = {image.bits()};
        const int stride[] = {int(image.bytesPerLine())};
        sws_scale(scale, frame.data, frame.linesize, 0, frame.height, destination, stride);
        currentVideo = std::move(image);
        lastPts = pts;
        present();
    }

    void present()
    {
        if (currentVideo.isNull())
            return;
        Presentation output{currentVideo, {}, {}, dvdSize.isValid() ? dvdSize : currentVideo.size(), aspect};
        const int64_t pts = lastPts;
        while (pictures.size() > 1 && pictures[1].base + pictures[1].image.start <= pts)
            pictures.pop_front();
        if (!pictures.empty()) {
            const auto &item = pictures.front();
            if (item.base + item.image.start <= pts &&
                (item.image.end < 0 || item.base + item.image.end > pts)) {
                output.overlay = renderSubpicture(item.image, clut, highlight);
                output.overlayArea = item.image.area;
            }
        }
        callbacks.frame(std::move(output));
    }

    void resetAudio()
    {
        if (sink)
            sink->reset();
        sink.reset();
        outputDevice = nullptr;
        swr_free(&resample);
        audioWritten = 0;
    }

    void writeAudio(const AVFrame &frame, int64_t pts)
    {
        if (!sink) {
            QAudioFormat format;
            format.setSampleRate(sampleRate);
            format.setChannelCount(2);
            format.setSampleFormat(QAudioFormat::Int16);
            const auto device = QMediaDevices::defaultAudioOutput();
            if (device.isNull() || !device.isFormatSupported(format))
                return;
            sink = std::make_unique<QAudioSink>(device, format);
            sink->setBufferSize(audioBytesPerMs * 120);
            outputDevice = sink->start();
            audioStart = pts;
        }
        if (!outputDevice)
            return;
        AVChannelLayout stereo = AV_CHANNEL_LAYOUT_STEREO;
        if (!resample) {
            AVChannelLayout inputLayout{};
            if (av_channel_layout_copy(&inputLayout, &frame.ch_layout) < 0)
                return;
            const int result = swr_alloc_set_opts2(&resample, &stereo, AV_SAMPLE_FMT_S16, sampleRate,
                &inputLayout, static_cast<AVSampleFormat>(frame.format), frame.sample_rate, 0, nullptr);
            av_channel_layout_uninit(&inputLayout);
            if (result < 0 || swr_init(resample) < 0) {
                swr_free(&resample);
                return;
            }
        }
        const int capacity = swr_get_out_samples(resample, frame.nb_samples);
        if (capacity <= 0)
            return;
        QByteArray samples(capacity * 4, Qt::Uninitialized);
        auto *data = reinterpret_cast<uint8_t *>(samples.data());
        const int count = swr_convert(resample, &data, capacity,
            const_cast<const uint8_t **>(frame.extended_data), frame.nb_samples);
        for (int written = 0; written < count * 4 && !interrupted();) {
            pump();
            if (interrupted() || !mayWriteAudio(sink->error()))
                break;
            const qint64 size = paused ? 0 : std::min<qint64>(sink->bytesFree(), count * 4 - written);
            if (size <= 0) {
                sleep(5);
                continue;
            }
            const qint64 amount = outputDevice->write(samples.constData() + written, size);
            if (amount < 0)
                break;
            if (amount == 0)
                sleep(5);
            written += amount;
            audioWritten += amount;
        }
    }

    void drainAudio()
    {
        while (sink && !interrupted() && sink->error() == QAudio::NoError &&
               (paused || sink->processedUSecs() / 1000 + 1 < audioWritten / audioBytesPerMs)) {
            sleep(5);
            pump();
        }
    }

    void holdStill()
    {
        QElapsedTimer timer;
        timer.start();
        int64_t elapsed = 0;
        while (!interrupted() && !refreshStill) {
            const auto interval = timer.restart();
            if (!paused)
                elapsed += interval;
            if (stillSeconds != 255 && elapsed >= stillSeconds * 1000) {
                dvdnav_still_skip(nav);
                break;
            }
            sleep(10);
            pump();
        }
        refreshStill = false;
    }

    PlaybackCallbacks callbacks;
    bool audioEnabled;
    std::mutex mutex;
    std::condition_variable changed;
    std::deque<Command> queue;
    bool shutdown = false;
    bool quitting = false;
    bool stopped = false;
    QString nextPath;
    std::unique_ptr<QThread> worker;

    dvdnav_t *nav = nullptr;
    Boundary boundary = Boundary::None;
    bool dropSegment = false;
    std::array<uint8_t, 2048> block{};
    int blockOffset = 0;
    int blockSize = 0;
    int stillSeconds = 0;
    bool refreshStill = false;
    uint32_t previousNavEnd = 0;
    std::optional<pci_t> menuPci;
    int audioStream = -1;
    int spuStream = -1;
    QSize dvdSize;
    double aspect = 0;
    DvdClut clut{};
    Highlight highlight;
    struct TimedPicture { Subpicture image; int64_t base; };
    std::deque<TimedPicture> pictures;
    QByteArray spuBytes;
    int64_t spuPts = 0;
    QImage currentVideo;
    int64_t lastPts = 0;

    bool paused = false;
    bool clockReady = false;
    QElapsedTimer wall;
    int64_t wallBase = 0;
    int64_t pauseAt = 0;
    std::unique_ptr<QAudioSink> sink;
    QIODevice *outputDevice = nullptr;
    SwrContext *resample = nullptr;
    int64_t audioStart = 0;
    int64_t audioWritten = 0;
};

Playback::Playback(PlaybackCallbacks callbacks, bool audioEnabled)
    : state(std::make_unique<State>(std::move(callbacks), audioEnabled)) {}
Playback::~Playback() = default;

void Playback::open(const QString &path)
{
    if (!path.isEmpty())
        state->post({Action::Stop, {}, path});
}

void Playback::command(Action action, QPoint position)
{
    state->post({action, position, {}});
}
