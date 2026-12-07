#pragma once

#include <QByteArray>
#include <QString>
#include <QStringList>

struct DvdSource {
    QByteArray path;
    QString error;
};

DvdSource resolveDvdSource(const QString &path);
QStringList dvdDrivePaths();
QString dvdDriveRoot(QString path);
