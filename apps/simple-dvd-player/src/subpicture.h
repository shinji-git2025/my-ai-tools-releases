#pragma once

#include <QByteArray>
#include <QImage>
#include <QRect>
#include <array>
#include <cstdint>
#include <vector>

using DvdClut = std::array<uint32_t, 16>;

struct Subpicture {
    QRect area;
    QImage indices;
    uint16_t colors = 0;
    uint16_t opacity = 0;
    int start = 0;
    int end = -1;
};

struct Highlight {
    QRect area;
    uint16_t colors = 0;
    uint16_t opacity = 0;
};

std::vector<Subpicture> decodeSubpicture(const QByteArray &packet);
QImage renderSubpicture(const Subpicture &picture, const DvdClut &clut,
                        const Highlight &highlight);
