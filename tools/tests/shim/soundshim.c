/* Test-only: record a test game's sound to files instead of playing it.
 *
 * On a Mac the engine and SDL both play through AudioQueue. This shim, injected with
 * DYLD_INSERT_LIBRARIES, takes the place of those calls. It hands each buffer back when a real
 * device would have finished playing it, so the game runs on an honest clock and nothing is heard.
 *
 * Each queue writes one file into $PORTAL2_TEST_SOUND_DIR, named
 * <number>_<start time in microseconds since 1970>_<rate>_<channels>_<s16 or f32>.raw
 * A queue that runs dry or is stopped leaves silence, so a place in the file is also a time.
 */
#include <AudioToolbox/AudioToolbox.h>
#include <fcntl.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { MAX_BUFFERS = 256, MAX_LISTENERS = 4 };

typedef struct {
    AudioStreamBasicDescription format;
    AudioQueueOutputCallback callback;
    void *user;
    CFRunLoopRef loop;
    CFStringRef mode;
    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t changed;
    AudioQueueBufferRef queued[MAX_BUFFERS], owned[MAX_BUFFERS];
    int first, count, owned_count;
    bool running, dead;
    int file;
    double start;
    long long frames;
    struct { AudioQueuePropertyListenerProc proc; void *user; } listeners[MAX_LISTENERS];
} Queue;

static double seconds(void) {
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1e9;
}

static void give_back(Queue *queue, AudioQueueBufferRef buffer) {
    if (!queue->loop) {
        queue->callback(queue->user, (AudioQueueRef)queue, buffer);
        return;
    }
    CFRunLoopPerformBlock(queue->loop, queue->mode, ^{
        if (!queue->dead) queue->callback(queue->user, (AudioQueueRef)queue, buffer);
    });
    CFRunLoopWakeUp(queue->loop);
}

static void open_file(Queue *queue) {
    static int number;
    char path[1200];
    const char *kind = queue->format.mFormatFlags & kAudioFormatFlagIsFloat ? "f" : "s";
    snprintf(path, sizeof(path), "%s/%d_%llu_%d_%d_%s%d.raw", getenv("PORTAL2_TEST_SOUND_DIR"),
             __sync_fetch_and_add(&number, 1), clock_gettime_nsec_np(CLOCK_REALTIME) / 1000,
             (int)queue->format.mSampleRate, (int)queue->format.mChannelsPerFrame, kind,
             (int)queue->format.mBitsPerChannel);
    queue->file = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    queue->start = seconds();
}

static void write_silence(Queue *queue, long long frames) {
    static const char zeros[4096];
    size_t left = frames * queue->format.mBytesPerFrame;
    while (left) {
        size_t size = left < sizeof(zeros) ? left : sizeof(zeros);
        write(queue->file, zeros, size);
        left -= size;
    }
    queue->frames += frames;
}

static void *play(void *argument) {
    Queue *queue = argument;
    const double rate = queue->format.mSampleRate;
    pthread_setname_np("soundshim");
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    pthread_mutex_lock(&queue->lock);
    while (!queue->dead) {
        bool dry = false;
        while (!queue->dead && (!queue->running || !queue->count)) {
            dry = true;
            pthread_cond_wait(&queue->changed, &queue->lock);
        }
        if (queue->dead) break;
        if (queue->file < 0) {
            open_file(queue);
        } else if (dry) {
            long long late = (seconds() - queue->start) * rate - queue->frames;
            if (late > 0) write_silence(queue, late);
        }
        AudioQueueBufferRef buffer = queue->queued[queue->first];
        queue->first = (queue->first + 1) % MAX_BUFFERS;
        queue->count--;
        write(queue->file, buffer->mAudioData, buffer->mAudioDataByteSize);
        queue->frames += buffer->mAudioDataByteSize / queue->format.mBytesPerFrame;
        double wait = queue->start + queue->frames / rate - seconds();
        pthread_mutex_unlock(&queue->lock);
        if (wait > 0) usleep(wait * 1e6);
        give_back(queue, buffer);
        pthread_mutex_lock(&queue->lock);
    }
    pthread_mutex_unlock(&queue->lock);
    return NULL;
}

static void set_running(Queue *queue, bool running) {
    pthread_mutex_lock(&queue->lock);
    bool changed = queue->running != running;
    queue->running = running;
    pthread_cond_signal(&queue->changed);
    pthread_mutex_unlock(&queue->lock);
    for (int i = 0; changed && i < MAX_LISTENERS; ++i)
        if (queue->listeners[i].proc)
            queue->listeners[i].proc(queue->listeners[i].user, (AudioQueueRef)queue,
                                     kAudioQueueProperty_IsRunning);
}

static OSStatus new_output(const AudioStreamBasicDescription *format,
                           AudioQueueOutputCallback callback, void *user, CFRunLoopRef loop,
                           CFStringRef mode, UInt32 flags, AudioQueueRef *out) {
    Queue *queue = calloc(1, sizeof(*queue));
    queue->format = *format;
    queue->callback = callback;
    queue->user = user;
    queue->mode = mode ? mode : kCFRunLoopCommonModes;
    queue->file = -1;
    if (loop) {
        queue->loop = loop;
        // a run loop with nothing in it returns at once instead of waiting
        CFRunLoopAddTimer(loop, CFRunLoopTimerCreateWithHandler(
            NULL, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0, ^(CFRunLoopTimerRef timer) {}),
            queue->mode);
    }
    pthread_mutex_init(&queue->lock, NULL);
    pthread_cond_init(&queue->changed, NULL);
    pthread_create(&queue->thread, NULL, play, queue);
    *out = (AudioQueueRef)queue;
    return noErr;
}

static OSStatus allocate_buffer(AudioQueueRef ref, UInt32 size, AudioQueueBufferRef *out) {
    Queue *queue = (Queue *)ref;
    if (queue->owned_count == MAX_BUFFERS) return kAudio_ParamError;
    AudioQueueBuffer buffer = {.mAudioDataBytesCapacity = size, .mAudioData = calloc(1, size)};
    *out = malloc(sizeof(buffer));
    memcpy(*out, &buffer, sizeof(buffer));
    queue->owned[queue->owned_count++] = *out;
    return noErr;
}

static OSStatus enqueue_buffer(AudioQueueRef ref, AudioQueueBufferRef buffer, UInt32 packets,
                               const AudioStreamPacketDescription *descriptions) {
    Queue *queue = (Queue *)ref;
    pthread_mutex_lock(&queue->lock);
    bool room = queue->count < MAX_BUFFERS;
    if (room) queue->queued[(queue->first + queue->count++) % MAX_BUFFERS] = buffer;
    pthread_cond_signal(&queue->changed);
    pthread_mutex_unlock(&queue->lock);
    return room ? noErr : kAudio_ParamError;
}

static OSStatus start(AudioQueueRef ref, const AudioTimeStamp *when) {
    set_running((Queue *)ref, true);
    return noErr;
}

static OSStatus stop(AudioQueueRef ref, Boolean immediate) {
    Queue *queue = (Queue *)ref;
    set_running(queue, false);
    // a real queue gives back the buffers it did not play, and the callback may queue them again
    AudioQueueBufferRef left[MAX_BUFFERS];
    pthread_mutex_lock(&queue->lock);
    int count = queue->count;
    for (int i = 0; i < count; ++i) left[i] = queue->queued[(queue->first + i) % MAX_BUFFERS];
    queue->count = 0;
    pthread_mutex_unlock(&queue->lock);
    for (int i = 0; i < count; ++i) give_back(queue, left[i]);
    return noErr;
}

// the queue itself is never freed, because a run loop may still hold one of its blocks
static OSStatus dispose(AudioQueueRef ref, Boolean immediate) {
    Queue *queue = (Queue *)ref;
    pthread_mutex_lock(&queue->lock);
    queue->dead = true;
    pthread_cond_signal(&queue->changed);
    pthread_mutex_unlock(&queue->lock);
    pthread_join(queue->thread, NULL);
    for (int i = 0; i < queue->owned_count; ++i) {
        free(queue->owned[i]->mAudioData);
        free(queue->owned[i]);
    }
    if (queue->file >= 0) close(queue->file);
    return noErr;
}

static OSStatus get_property(AudioQueueRef ref, AudioQueuePropertyID property, void *data,
                             UInt32 *size) {
    if (property != kAudioQueueProperty_IsRunning) return kAudioQueueErr_InvalidProperty;
    *(UInt32 *)data = ((Queue *)ref)->running;
    *size = sizeof(UInt32);
    return noErr;
}

static OSStatus add_listener(AudioQueueRef ref, AudioQueuePropertyID property,
                             AudioQueuePropertyListenerProc proc, void *user) {
    Queue *queue = (Queue *)ref;
    for (int i = 0; property == kAudioQueueProperty_IsRunning && i < MAX_LISTENERS; ++i) {
        if (!queue->listeners[i].proc) {
            queue->listeners[i].proc = proc;
            queue->listeners[i].user = user;
            break;
        }
    }
    return noErr;
}

static OSStatus remove_listener(AudioQueueRef ref, AudioQueuePropertyID property,
                                AudioQueuePropertyListenerProc proc, void *user) {
    Queue *queue = (Queue *)ref;
    for (int i = 0; i < MAX_LISTENERS; ++i)
        if (queue->listeners[i].proc == proc && queue->listeners[i].user == user)
            queue->listeners[i].proc = NULL;
    return noErr;
}

// dispose frees every buffer of a queue
static OSStatus free_buffer(AudioQueueRef ref, AudioQueueBufferRef buffer) { return noErr; }
static OSStatus prime(AudioQueueRef ref, UInt32 frames, UInt32 *prepared) { return noErr; }
static OSStatus flush(AudioQueueRef ref) { return noErr; }
static OSStatus set_parameter(AudioQueueRef ref, AudioQueueParameterID parameter,
                              AudioQueueParameterValue value) { return noErr; }
static OSStatus set_property(AudioQueueRef ref, AudioQueuePropertyID property, const void *data,
                             UInt32 size) { return noErr; }

#define REPLACE(ours, theirs) \
    __attribute__((used, section("__DATA,__interpose"))) static struct { \
        const void *with, *what; \
    } replace_##ours = {(const void *)ours, (const void *)theirs}

REPLACE(new_output, AudioQueueNewOutput);
REPLACE(allocate_buffer, AudioQueueAllocateBuffer);
REPLACE(free_buffer, AudioQueueFreeBuffer);
REPLACE(enqueue_buffer, AudioQueueEnqueueBuffer);
REPLACE(prime, AudioQueuePrime);
REPLACE(start, AudioQueueStart);
REPLACE(stop, AudioQueueStop);
REPLACE(flush, AudioQueueFlush);
REPLACE(dispose, AudioQueueDispose);
REPLACE(get_property, AudioQueueGetProperty);
REPLACE(set_property, AudioQueueSetProperty);
REPLACE(set_parameter, AudioQueueSetParameter);
REPLACE(add_listener, AudioQueueAddPropertyListener);
REPLACE(remove_listener, AudioQueueRemovePropertyListener);
