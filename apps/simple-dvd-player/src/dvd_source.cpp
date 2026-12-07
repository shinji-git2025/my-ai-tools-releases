#include "dvd_source.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>

#ifdef Q_OS_WIN
#include <windows.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <linux/cdrom.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace {
QString inaccessible()
{
    return QStringLiteral("DVD の読み取り権限がありません");
}

QString invalidDvd()
{
    return QStringLiteral("有効な DVD-Video フォルダではありません");
}

QString noMedia()
{
    return QStringLiteral("DVD が挿入されていません");
}

#ifdef Q_OS_WIN
std::wstring nativePath(const QString &path)
{
    return QDir::toNativeSeparators(path).toStdWString();
}

class SuppressDriveDialog {
public:
    SuppressDriveDialog()
        : active(SetThreadErrorMode(SEM_FAILCRITICALERRORS, &previous)) {}
    ~SuppressDriveDialog()
    {
        if (active)
            SetThreadErrorMode(previous, nullptr);
    }
private:
    DWORD previous = 0;
    BOOL active;
};

QString driveError(DWORD error)
{
    if (error == ERROR_ACCESS_DENIED || error == ERROR_SHARING_VIOLATION)
        return inaccessible();
    if (error == ERROR_NOT_READY || error == ERROR_NO_MEDIA_IN_DRIVE)
        return noMedia();
    if (error == ERROR_PATH_NOT_FOUND || error == ERROR_FILE_NOT_FOUND)
        return invalidDvd();
    return QStringLiteral("DVD を読み取れません。ドライブとディスクを確認してください");
}
#endif
}

QString dvdDriveRoot(QString path)
{
    path = path.trimmed();
    path.replace(QChar('\\'), QChar('/'));
    if (path.startsWith(QStringLiteral("//./")))
        path.remove(0, 4);
    if ((path.size() == 2 || (path.size() == 3 && path[2] == QChar('/'))) &&
        path[1] == QChar(':') && path[0].toUpper() >= QChar('A') &&
        path[0].toUpper() <= QChar('Z'))
        return path.left(2).toUpper() + QChar('/');
    return {};
}

QStringList dvdDrivePaths()
{
    QStringList drives;
#ifdef Q_OS_WIN
    const DWORD mask = GetLogicalDrives();
    for (int i = 0; i < 26; ++i) {
        if (!(mask & (1UL << i)))
            continue;
        const QString root = QString(QChar(char('A' + i))) + QStringLiteral(":/");
        if (GetDriveTypeW(nativePath(root).c_str()) == DRIVE_CDROM)
            drives.append(QDir::toNativeSeparators(root));
    }
#endif
    return drives;
}

DvdSource resolveDvdSource(const QString &path)
{
    QString directory = path;
#ifdef Q_OS_WIN
    const SuppressDriveDialog suppress;
    const QString root = dvdDriveRoot(path);
    if (!root.isEmpty()) {
        const auto drive = nativePath(root);
        const UINT type = GetDriveTypeW(drive.c_str());
        if (type == DRIVE_NO_ROOT_DIR || type == DRIVE_UNKNOWN)
            return {{}, QStringLiteral("指定されたドライブが見つかりません")};
        if (type == DRIVE_CDROM &&
            !GetVolumeInformationW(drive.c_str(), nullptr, 0, nullptr, nullptr, nullptr, nullptr, 0))
            return {{}, driveError(GetLastError())};
        directory = root;
    }
    directory = QDir::cleanPath(QDir(directory).absolutePath());
    const auto ifo = nativePath(QDir(directory).filePath(QStringLiteral("VIDEO_TS/VIDEO_TS.IFO")));
    const HANDLE file = CreateFileW(ifo.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE |
                                   FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL,
                                   nullptr);
    if (file == INVALID_HANDLE_VALUE)
        return {{}, driveError(GetLastError())};
    CloseHandle(file);
    // The executable manifest sets the process ANSI code page to UTF-8.
    return {QDir::toNativeSeparators(directory).toUtf8(), {}};
#else
    if (!QFileInfo(path).isDir()) {
        const auto filename = QFile::encodeName(path);
        struct stat metadata{};
        if (::stat(filename.constData(), &metadata) == 0 && !S_ISBLK(metadata.st_mode))
            return {{}, invalidDvd()};
        const int fd = ::open(filename.constData(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0)
            return {{}, errno == EACCES || errno == EPERM ? inaccessible() : noMedia()};
        const int drive = ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT);
        ::close(fd);
        if (drive == CDS_NO_DISC || drive == CDS_TRAY_OPEN || drive == CDS_DRIVE_NOT_READY)
            return {{}, noMedia()};
        return {filename, {}};
    }
    const QFileInfo ifo(QDir(directory).filePath(QStringLiteral("VIDEO_TS/VIDEO_TS.IFO")));
    if (!ifo.isReadable())
        return {{}, ifo.exists() ? inaccessible() : invalidDvd()};
    return {QFile::encodeName(QDir(directory).absolutePath()), {}};
#endif
}
