#include "playback.h"
#include "dvd_source.h"

#include <QApplication>
#include <QFileDialog>
#include <QHBoxLayout>
#include <QInputDialog>
#include <QIcon>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <algorithm>
#include <utility>
#include <QMouseEvent>
#include <QPainter>
#include <QPushButton>
#include <QStyle>
#include <QVBoxLayout>
#include <QWidget>
#include <QTimer>

class Screen : public QWidget {
public:
    explicit Screen(QWidget *parent) : QWidget(parent)
    {
        setMouseTracking(true);
        setFocusPolicy(Qt::StrongFocus);
        setMinimumSize(320, 180);
    }

    void showFrame(Presentation frame)
    {
        presentation = std::move(frame);
        update();
    }

    std::function<void(Action, QPoint)> send;

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter painter(this);
        painter.fillRect(rect(), Qt::black);
        if (presentation.video.isNull())
            return;
        const QRectF target = videoRect();
        painter.setRenderHint(QPainter::SmoothPixmapTransform);
        painter.drawImage(target, presentation.video);
        if (!presentation.overlay.isNull() && presentation.dvdSize.isValid()) {
            const qreal x = target.width() / presentation.dvdSize.width();
            const qreal y = target.height() / presentation.dvdSize.height();
            const auto area = presentation.overlayArea;
            painter.drawImage(QRectF(target.x() + area.x() * x, target.y() + area.y() * y,
                                     area.width() * x, area.height() * y), presentation.overlay);
        }
    }

    void mouseMoveEvent(QMouseEvent *event) override { point(Action::Hover, event->position()); }
    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton)
            point(Action::Click, event->position());
    }

    void keyPressEvent(QKeyEvent *event) override
    {
        Action action;
        switch (event->key()) {
        case Qt::Key_Up: action = Action::Up; break;
        case Qt::Key_Down: action = Action::Down; break;
        case Qt::Key_Left: action = Action::Left; break;
        case Qt::Key_Right: action = Action::Right; break;
        case Qt::Key_Return:
        case Qt::Key_Enter: action = Action::Activate; break;
        case Qt::Key_Space: action = Action::Pause; break;
        default: QWidget::keyPressEvent(event); return;
        }
        send(action, {});
    }

private:
    QRectF videoRect() const
    {
        if (presentation.video.isNull())
            return {};
        const qreal aspect = presentation.aspect > 0 ? presentation.aspect :
            qreal(presentation.video.width()) / presentation.video.height();
        const qreal w = std::min(qreal(width()), height() * aspect);
        const qreal h = w / aspect;
        return {(width() - w) / 2, (height() - h) / 2, w, h};
    }

    void point(Action action, QPointF point)
    {
        const QRectF target = videoRect();
        if (!target.isEmpty() && target.contains(point) && presentation.dvdSize.isValid()) {
            const int width = presentation.dvdSize.width();
            const int height = presentation.dvdSize.height();
            const auto cursor = point - target.topLeft();
            send(action, {std::min(width - 1, int(cursor.x() * width / target.width())),
                          std::min(height - 1, int(cursor.y() * height / target.height()))});
        }
    }

    Presentation presentation;
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    QWidget window;
    window.setWindowTitle(QStringLiteral("Simple DVD Player"));
    window.resize(880, 560);
    auto *layout = new QVBoxLayout(&window);
    auto *screen = new Screen(&window);
    auto *controls = new QHBoxLayout;
    auto *status = new QLabel(QStringLiteral("DVD ドライブまたはフォルダを開いてください"), &window);
    layout->addWidget(screen, 1);
    layout->addLayout(controls);
    layout->addWidget(status);

    Playback playback({
        [screen](Presentation frame) {
            QMetaObject::invokeMethod(screen, [screen, frame = std::move(frame)]() mutable {
                screen->showFrame(std::move(frame));
            }, Qt::QueuedConnection);
        },
        [status](QString message) {
            QMetaObject::invokeMethod(status, [status, message = std::move(message)] {
                status->setText(message);
            }, Qt::QueuedConnection);
        }
    });
    screen->send = [&playback](Action action, QPoint point) { playback.command(action, point); };

    auto button = [&](const QString &title, QStyle::StandardPixmap icon, auto slot) {
        auto *control = new QPushButton(&window);
        control->setIcon(control->style()->standardIcon(icon, nullptr, control));
        control->setIconSize(QSize(24, 24));
        control->setMinimumSize(44, 38);
        control->setFocusPolicy(Qt::StrongFocus);
        control->setToolTip(title);
        control->setAccessibleName(title);
        controls->addWidget(control);
        QObject::connect(control, &QPushButton::clicked, &window, [=] {
            slot();
            screen->setFocus();
        });
    };
    button(QStringLiteral("DVD ドライブを開く"), QStyle::SP_DriveDVDIcon, [&] {
        bool accepted = false;
#ifdef Q_OS_WIN
        const auto drives = dvdDrivePaths();
        if (drives.isEmpty()) {
            status->setText(QStringLiteral("DVD ドライブが見つかりません"));
            return;
        }
        const auto path = QInputDialog::getItem(&window, QStringLiteral("DVD ドライブを開く"),
            QStringLiteral("ドライブ"), drives, 0, false, &accepted);
#else
        const auto path = QInputDialog::getText(&window, QStringLiteral("DVD ドライブを開く"),
            QStringLiteral("デバイスパス"), QLineEdit::Normal, QStringLiteral("/dev/sr0"), &accepted);
#endif
        if (accepted)
            playback.open(path);
    });
    button(QStringLiteral("DVD フォルダを開く"), QStyle::SP_DirOpenIcon, [&] {
        playback.open(QFileDialog::getExistingDirectory(&window, QStringLiteral("VIDEO_TS を含むフォルダ")));
    });
    controls->addSpacing(12);
    auto actionButton = [&](const QString &title, QStyle::StandardPixmap icon, Action action) {
        button(title, icon, [&playback, action] { playback.command(action); });
    };
    actionButton(QStringLiteral("再生・一時停止"), QStyle::SP_MediaPlay, Action::Pause);
    actionButton(QStringLiteral("停止"), QStyle::SP_MediaStop, Action::Stop);
    actionButton(QStringLiteral("前のチャプター"), QStyle::SP_MediaSkipBackward, Action::Previous);
    actionButton(QStringLiteral("次のチャプター"), QStyle::SP_MediaSkipForward, Action::Next);
    actionButton(QStringLiteral("DVD メニュー"), QStyle::SP_FileDialogListView, Action::Menu);
    controls->addStretch();

    window.show();
    screen->setFocus();
    const auto arguments = app.arguments();
    if (arguments.size() == 2 && arguments.at(1) == QStringLiteral("--verify-startup")) {
        // Let Qt create the native window and process its initial events.
        QTimer::singleShot(0, &window, [&] {
            const auto buttons = window.findChildren<QPushButton *>(Qt::FindDirectChildrenOnly);
            const bool controlsReady = buttons.size() == 7 &&
                std::all_of(buttons.cbegin(), buttons.cend(), [](const QPushButton *control) {
                    return !control->icon().pixmap(control->iconSize()).isNull() &&
                        !control->toolTip().isEmpty() &&
                        control->accessibleName() == control->toolTip() &&
                        control->focusPolicy() == Qt::StrongFocus;
                });
            app.exit(window.isVisible() && window.windowHandle() && window.winId() && controlsReady ? 0 : 1);
        });
    } else if (arguments.size() == 2) {
        playback.open(arguments.at(1));
    }
    return app.exec();
}
