#pragma once

#include <QtMultimedia/qaudio.h>

inline bool mayWriteAudio(QAudio::Error error)
{
    // An empty push buffer needs more input, not a reset. A successful
    // Windows QAudioSink write changes UnderrunError back to NoError.
    return error == QAudio::NoError || error == QAudio::UnderrunError;
}
