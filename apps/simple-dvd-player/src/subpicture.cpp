#include "subpicture.h"

#include <algorithm>

namespace {
int word(const uchar *data)
{
    return data[0] * 256 + data[1];
}

QImage bitmap(const uchar *data, int dataEnd, QRect area, const std::array<int, 2> &offset)
{
    if (area.isEmpty() || area.right() >= 720 || area.bottom() >= 576)
        return {};
    QImage image(area.size(), QImage::Format_Grayscale8);
    if (image.isNull())
        return {};
    for (int field = 0; field < 2; ++field) {
        int nibble = offset[field] * 2;
        auto read = [&]() -> int {
            if (nibble < 8 || nibble >= dataEnd * 2)
                return -1;
            const int byte = data[nibble / 2];
            return nibble++ % 2 == 0 ? byte >> 4 : byte & 15;
        };
        for (int y = field; y < image.height(); y += 2) {
            int x = 0;
            while (x < image.width()) {
                int code = read();
                for (int limit = 4; limit <= 64 && code >= 0 && code < limit; limit *= 4) {
                    const int next = read();
                    code = next < 0 ? -1 : code * 16 + next;
                }
                if (code < 0)
                    return {};
                const int remaining = image.width() - x;
                const int run = code >> 2 ? code >> 2 : remaining;
                if (run > remaining)
                    return {};
                std::fill_n(image.scanLine(y) + x, run, code & 3);
                x += run;
            }
            nibble = (nibble + 1) & ~1;
        }
    }
    return image;
}

QRgb color(uint32_t yuv, int alpha)
{
    const int y = int((yuv >> 16) & 255) - 16;
    const int cr = int((yuv >> 8) & 255) - 128;
    const int cb = int(yuv & 255) - 128;
    auto channel = [](int value) { return std::clamp((value + 128) >> 8, 0, 255); };
    return qRgba(channel(298 * y + 409 * cr), channel(298 * y - 100 * cb - 208 * cr),
                 channel(298 * y + 516 * cb), alpha * 17);
}
}

std::vector<Subpicture> decodeSubpicture(const QByteArray &packet)
{
    if (packet.size() < 8)
        return {};
    const auto *data = reinterpret_cast<const uchar *>(packet.constData());
    const int size = word(data);
    const int first = word(data + 2);
    if (size > packet.size() || first < 4 || first + 4 > size)
        return {};

    std::vector<Subpicture> pictures;
    Subpicture current;
    std::array<int, 2> offsets{};
    bool visible = false;
    for (int sequence = first; sequence + 4 <= size;) {
        const int date = word(data + sequence) * 1024 / 90;
        const int next = word(data + sequence + 2);
        if (next != sequence && (next < sequence + 5 || next + 4 > size))
            return {};
        int cursor = sequence + 4;
        const int limit = next == sequence ? size : next;
        while (cursor < limit && data[cursor] != 0xff) {
            const int command = data[cursor++];
            if (command <= 2) {
                visible = command != 2;
                continue;
            }
            const int lengths[] = {0, 0, 0, 2, 2, 6, 4, 2};
            if (command > 7 || cursor + lengths[command] > limit)
                return {};
            const uchar *arg = data + cursor;
            int extra = lengths[command];
            switch (command) {
            case 3: current.colors = word(arg); break;
            case 4: current.opacity = word(arg); break;
            case 5:
                current.area = QRect(QPoint(word(arg) >> 4, word(arg + 3) >> 4),
                                     QPoint(word(arg + 1) & 4095, word(arg + 4) & 4095));
                break;
            case 6: offsets = {word(arg), word(arg + 2)}; break;
            case 7: extra = word(arg); break;
            }
            if (extra < lengths[command] || cursor + extra > limit)
                return {};
            cursor += extra;
        }
        if (cursor == limit)
            return {};
        if (!pictures.empty())
            pictures.back().end = date;
        if (visible) {
            current.indices = bitmap(data, first, current.area, offsets);
            current.start = date;
            if (!current.indices.isNull())
                pictures.push_back(current);
        }
        if (next == sequence)
            break;
        sequence = next;
    }
    return pictures;
}

QImage renderSubpicture(const Subpicture &picture, const DvdClut &clut,
                        const Highlight &highlight)
{
    QImage image(picture.indices.size(), QImage::Format_ARGB32);
    if (image.isNull())
        return {};
    std::array<QRgb, 4> normal{}, selected{};
    for (int i = 0; i < 4; ++i) {
        normal[i] = color(clut[(picture.colors >> (4 * i)) & 15],
                          (picture.opacity >> (4 * i)) & 15);
        selected[i] = color(clut[(highlight.colors >> (4 * i)) & 15],
                            (highlight.opacity >> (4 * i)) & 15);
    }
    for (int y = 0; y < image.height(); ++y) {
        auto *line = reinterpret_cast<QRgb *>(image.scanLine(y));
        const uchar *indices = picture.indices.constScanLine(y);
        for (int x = 0; x < image.width(); ++x) {
            const bool active = highlight.area.contains(picture.area.topLeft() + QPoint(x, y));
            line[x] = (active ? selected : normal)[indices[x]];
        }
    }
    return image;
}
