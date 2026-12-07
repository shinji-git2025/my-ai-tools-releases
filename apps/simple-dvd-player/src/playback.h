#pragma once

#include <QImage>
#include <QPoint>
#include <QString>
#include <functional>
#include <memory>

enum class Action {
    Pause, Stop, Menu, Previous, Next, Up, Down, Left, Right, Activate, Hover, Click
};

struct Presentation {
    QImage video;
    QImage overlay;
    QRect overlayArea;
    QSize dvdSize;
    double aspect = 0;
};

struct PlaybackCallbacks {
    std::function<void(Presentation)> frame;
    std::function<void(QString)> status;
    // Optional observation of decoded audio, independent of an output device.
    std::function<void(int samples, int channels)> decodedAudio;
};

class Playback {
public:
    explicit Playback(PlaybackCallbacks callbacks, bool audioEnabled = true);
    ~Playback();
    void open(const QString &path);
    void command(Action action, QPoint position = {});

private:
    struct State;
    std::unique_ptr<State> state;
};
