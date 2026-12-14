/*
 * Wait-free mute callback for one generation of render sessions.
 *
 * Method order was checked against the public headers, not against an
 * unverified note:
 *   mingw-w64 include/audiopolicy.h IAudioSessionEventsVtbl
 *   wine include/audiopolicy.idl IAudioSessionControl / IAudioSessionControl2
 *   wine include/audioclient.idl ISimpleAudioVolume
 *   mingw-w64 include/audiosessiontypes.h AudioSessionState
 * OnSimpleVolumeChanged is vtable slot 5 (after QueryInterface, AddRef,
 * Release, OnDisplayNameChanged, OnIconPathChanged).
 *
 * The callback never calls back into Core Audio, never unregisters, never
 * Release()s the final COM reference, and never enters the Python interpreter.
 * Destroy frees the block only after in-flight callbacks have left and every
 * slot reference is zero. Otherwise it leaks the block instead of freeing it
 * under a live callback.
 */

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define SINK_EXPORT __declspec(dllexport)
#define SINK_METHOD WINAPI
#else
#define SINK_EXPORT
#define SINK_METHOD
#endif

#if defined(_MSC_VER)
#define SINK_LOAD_I64(p) InterlockedCompareExchange64((volatile LONG64 *)(p), 0, 0)
#define SINK_STORE_I64(p, v) InterlockedExchange64((volatile LONG64 *)(p), (LONG64)(v))
#define SINK_LOAD_I32(p) InterlockedCompareExchange((volatile LONG *)(p), 0, 0)
#define SINK_EXCHANGE_I32(p, v) InterlockedExchange((volatile LONG *)(p), (LONG)(v))
#define SINK_INC_I32(p) InterlockedIncrement((volatile LONG *)(p))
#define SINK_DEC_I32(p) InterlockedDecrement((volatile LONG *)(p))
#else
#define SINK_LOAD_I64(p) __atomic_load_n((p), __ATOMIC_ACQUIRE)
#define SINK_STORE_I64(p, v) __atomic_store_n((p), (v), __ATOMIC_RELEASE)
#define SINK_LOAD_I32(p) __atomic_load_n((p), __ATOMIC_ACQUIRE)
#define SINK_EXCHANGE_I32(p, v) __atomic_exchange_n((p), (v), __ATOMIC_ACQ_REL)
#define SINK_INC_I32(p) __atomic_add_fetch((p), 1, __ATOMIC_ACQ_REL)
#define SINK_DEC_I32(p) __atomic_sub_fetch((p), 1, __ATOMIC_ACQ_REL)
#endif

enum { SINK_SPIN_LIMIT = 100000 };

typedef struct PlaybackUnmuteTable PlaybackUnmuteTable;

typedef struct PlaybackUnmuteSlot {
    void *lpVtbl;
    PlaybackUnmuteTable *table;
    int index;
    volatile int64_t generation;
    volatile int32_t pending;
    volatile int32_t dead;
    volatile int32_t refcount;
} PlaybackUnmuteSlot;

struct PlaybackUnmuteTable {
    int count;
    void *event;
    unsigned char context[16];
    int dropped_creator;
    volatile int32_t in_call;
    PlaybackUnmuteSlot *slots;
#if defined(_WIN32)
    void *vtable;
#endif
};

static void sink_signal(void *event) {
#if defined(_WIN32)
    if (event != NULL) {
        SetEvent((HANDLE)event);
    }
#else
    (void)event;
#endif
}

static void sink_enter(PlaybackUnmuteTable *table) {
    SINK_INC_I32(&table->in_call);
}

static void sink_leave(PlaybackUnmuteTable *table) {
    SINK_DEC_I32(&table->in_call);
}

static void sink_copy(void *dest, const void *src, size_t bytes) {
    unsigned char *out = (unsigned char *)dest;
    const unsigned char *in = (const unsigned char *)src;
    size_t index;
    if (out == NULL || in == NULL) {
        return;
    }
    for (index = 0; index < bytes; index++) {
        out[index] = in[index];
    }
}

static int sink_same(const unsigned char *left, const unsigned char *right, size_t bytes) {
    size_t index;
    if (left == NULL || right == NULL) {
        return 0;
    }
    for (index = 0; index < bytes; index++) {
        if (left[index] != right[index]) {
            return 0;
        }
    }
    return 1;
}

#if defined(_WIN32) && !defined(PLAYBACK_UNMUTE_SINK_SELFTEST)
static void *sink_alloc(size_t bytes) {
    if (bytes == 0) {
        return NULL;
    }
    return HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, bytes);
}

static void sink_free(void *block) {
    if (block != NULL) {
        HeapFree(GetProcessHeap(), 0, block);
    }
}
#else
static void *sink_alloc(size_t bytes) {
    if (bytes == 0) {
        return NULL;
    }
    return calloc(1, bytes);
}

static void sink_free(void *block) {
    free(block);
}
#endif

static int sink_guid_equal(const unsigned char *left, const unsigned char *right) {
    return sink_same(left, right, 16);
}

/* Queried by the loader before any session table is created. The callback
 * vtable itself is unchanged. */
SINK_EXPORT int playback_unmute_sink_abi_version(void) {
    return 1;
}

SINK_EXPORT int playback_unmute_sink_pointer_width(void) {
    return (int)sizeof(void *);
}

SINK_EXPORT int playback_unmute_note_mute(
    PlaybackUnmuteTable *table,
    int index,
    int muted,
    const unsigned char *context
) {
    PlaybackUnmuteSlot *slot;
    int64_t generation;
    if (table == NULL || index < 0 || index >= table->count || !muted) {
        return 0;
    }
    slot = &table->slots[index];
    if (sink_guid_equal(context, table->context)) {
        return 0;
    }
    generation = SINK_LOAD_I64(&slot->generation);
    if (generation == 0) {
        return 0;
    }
    SINK_EXCHANGE_I32(&slot->pending, 1);
    sink_signal(table->event);
    return 1;
}

SINK_EXPORT void playback_unmute_note_dead(PlaybackUnmuteTable *table, int index) {
    if (table == NULL || index < 0 || index >= table->count) {
        return;
    }
    SINK_EXCHANGE_I32(&table->slots[index].dead, 1);
    sink_signal(table->event);
}

#if defined(_WIN32)
static const unsigned char SINK_IID_UNKNOWN[16] = {
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46
};
/* 24918acc-64b3-37c1-8ca9-74a66e9957a8 little-endian */
static const unsigned char SINK_IID_EVENTS[16] = {
    0xCC, 0x8A, 0x91, 0x24, 0xB3, 0x64, 0xC1, 0x37,
    0x8C, 0xA9, 0x74, 0xA6, 0x6E, 0x99, 0x57, 0xA8
};

static long SINK_METHOD sink_query(PlaybackUnmuteSlot *self, const unsigned char *iid, void **out) {
    long hr = (long)0x80004002L;
    sink_enter(self->table);
    if (out != NULL) {
        *out = NULL;
    }
    if (iid != NULL && (sink_guid_equal(iid, SINK_IID_UNKNOWN) || sink_guid_equal(iid, SINK_IID_EVENTS))) {
        SINK_INC_I32(&self->refcount);
        if (out != NULL) {
            *out = self;
        }
        hr = 0;
    }
    sink_leave(self->table);
    return hr;
}

static unsigned long SINK_METHOD sink_addref(PlaybackUnmuteSlot *self) {
    unsigned long value;
    sink_enter(self->table);
    value = (unsigned long)SINK_INC_I32(&self->refcount);
    sink_leave(self->table);
    return value;
}

static unsigned long SINK_METHOD sink_release(PlaybackUnmuteSlot *self) {
    unsigned long value;
    sink_enter(self->table);
    value = (unsigned long)SINK_DEC_I32(&self->refcount);
    /* The block is freed only by playback_unmute_table_destroy. */
    sink_leave(self->table);
    return value;
}

static long SINK_METHOD sink_display(PlaybackUnmuteSlot *self, const void *name, const void *context) {
    (void)name;
    (void)context;
    sink_enter(self->table);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_icon(PlaybackUnmuteSlot *self, const void *path, const void *context) {
    (void)path;
    (void)context;
    sink_enter(self->table);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_volume(PlaybackUnmuteSlot *self, float volume, int muted, const unsigned char *context) {
    (void)volume;
    sink_enter(self->table);
    playback_unmute_note_mute(self->table, self->index, muted, context);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_channel(
    PlaybackUnmuteSlot *self,
    unsigned long count,
    float *levels,
    unsigned long changed,
    const unsigned char *context
) {
    (void)count;
    (void)levels;
    (void)changed;
    (void)context;
    sink_enter(self->table);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_group(PlaybackUnmuteSlot *self, const void *grouping, const void *context) {
    (void)grouping;
    (void)context;
    sink_enter(self->table);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_state(PlaybackUnmuteSlot *self, int state) {
    (void)state;
    sink_enter(self->table);
    sink_leave(self->table);
    return 0;
}

static long SINK_METHOD sink_disconnected(PlaybackUnmuteSlot *self, int reason) {
    (void)reason;
    sink_enter(self->table);
    playback_unmute_note_dead(self->table, self->index);
    sink_leave(self->table);
    return 0;
}

typedef struct SinkVtable {
    void *query;
    void *addref;
    void *release;
    void *display;
    void *icon;
    void *volume;
    void *channel;
    void *group;
    void *state;
    void *disconnected;
} SinkVtable;
#endif

SINK_EXPORT PlaybackUnmuteTable *playback_unmute_table_create(
    int count,
    void *event,
    const unsigned char context[16]
) {
    PlaybackUnmuteTable *table;
    int index;
    if (count <= 0 || count > 512 || context == NULL) {
        return NULL;
    }
    table = (PlaybackUnmuteTable *)sink_alloc(sizeof(*table));
    if (table == NULL) {
        return NULL;
    }
    table->slots = (PlaybackUnmuteSlot *)sink_alloc((size_t)count * sizeof(PlaybackUnmuteSlot));
    if (table->slots == NULL) {
        sink_free(table);
        return NULL;
    }
    table->count = count;
    table->event = event;
    sink_copy(table->context, context, 16);
#if defined(_WIN32)
    {
        SinkVtable *vtable = (SinkVtable *)sink_alloc(sizeof(*vtable));
        if (vtable == NULL) {
            sink_free(table->slots);
            sink_free(table);
            return NULL;
        }
        vtable->query = (void *)sink_query;
        vtable->addref = (void *)sink_addref;
        vtable->release = (void *)sink_release;
        vtable->display = (void *)sink_display;
        vtable->icon = (void *)sink_icon;
        vtable->volume = (void *)sink_volume;
        vtable->channel = (void *)sink_channel;
        vtable->group = (void *)sink_group;
        vtable->state = (void *)sink_state;
        vtable->disconnected = (void *)sink_disconnected;
        table->vtable = vtable;
    }
#endif
    for (index = 0; index < count; index++) {
        table->slots[index].table = table;
        table->slots[index].index = index;
        table->slots[index].refcount = 1;
#if defined(_WIN32)
        table->slots[index].lpVtbl = table->vtable;
#endif
    }
    return table;
}

SINK_EXPORT void *playback_unmute_table_slot(PlaybackUnmuteTable *table, int index) {
    if (table == NULL || index < 0 || index >= table->count) {
        return NULL;
    }
    return &table->slots[index];
}

SINK_EXPORT void playback_unmute_table_set_generation(
    PlaybackUnmuteTable *table,
    int index,
    int64_t generation
) {
    if (table == NULL || index < 0 || index >= table->count || generation == 0) {
        return;
    }
    SINK_STORE_I64(&table->slots[index].generation, generation);
}

SINK_EXPORT void playback_unmute_table_clear_generation(PlaybackUnmuteTable *table, int index) {
    if (table == NULL || index < 0 || index >= table->count) {
        return;
    }
    SINK_STORE_I64(&table->slots[index].generation, 0);
}

SINK_EXPORT int playback_unmute_table_take_pending(PlaybackUnmuteTable *table, int index) {
    if (table == NULL || index < 0 || index >= table->count) {
        return 0;
    }
    return SINK_EXCHANGE_I32(&table->slots[index].pending, 0) ? 1 : 0;
}

SINK_EXPORT int playback_unmute_table_take_dead(PlaybackUnmuteTable *table, int index) {
    if (table == NULL || index < 0 || index >= table->count) {
        return 0;
    }
    return SINK_EXCHANGE_I32(&table->slots[index].dead, 0) ? 1 : 0;
}

SINK_EXPORT int playback_unmute_table_any_pending(PlaybackUnmuteTable *table) {
    int index;
    if (table == NULL) {
        return 0;
    }
    for (index = 0; index < table->count; index++) {
        if (SINK_LOAD_I32(&table->slots[index].pending) || SINK_LOAD_I32(&table->slots[index].dead)) {
            return 1;
        }
    }
    return 0;
}

SINK_EXPORT void playback_unmute_table_debug_enter(PlaybackUnmuteTable *table) {
    if (table != NULL) {
        sink_enter(table);
    }
}

SINK_EXPORT void playback_unmute_table_debug_leave(PlaybackUnmuteTable *table) {
    if (table != NULL) {
        sink_leave(table);
    }
}

SINK_EXPORT int playback_unmute_table_destroy(PlaybackUnmuteTable *table) {
    int index;
    int spins = 0;
    if (table == NULL) {
        return 0;
    }
    if (!table->dropped_creator) {
        for (index = 0; index < table->count; index++) {
            SINK_DEC_I32(&table->slots[index].refcount);
        }
        table->dropped_creator = 1;
    }
    while (SINK_LOAD_I32(&table->in_call) != 0 && spins < SINK_SPIN_LIMIT) {
        spins++;
    }
    if (SINK_LOAD_I32(&table->in_call) != 0) {
        return 1;
    }
    for (index = 0; index < table->count; index++) {
        if (SINK_LOAD_I32(&table->slots[index].refcount) != 0) {
            return 1;
        }
    }
#if defined(_WIN32)
    sink_free(table->vtable);
#endif
    sink_free(table->slots);
    sink_free(table);
    return 0;
}

#if defined(_WIN32) && !defined(PLAYBACK_UNMUTE_SINK_SELFTEST)
int WINAPI DllMainCRTStartup(void *instance, unsigned long reason, void *reserved) {
    (void)instance;
    (void)reason;
    (void)reserved;
    return 1;
}
#endif

#if defined(PLAYBACK_UNMUTE_SINK_SELFTEST)
#include <stdio.h>

static int fail(const char *message) {
    fprintf(stderr, "playback_unmute_sink self-test failed: %s\n", message);
    return 1;
}

int main(void) {
    unsigned char context[16];
    unsigned char other[16];
    PlaybackUnmuteTable *table;
    PlaybackUnmuteTable *busy;
    memset(context, 0x11, sizeof(context));
    memset(other, 0x22, sizeof(other));
    table = playback_unmute_table_create(2, NULL, context);
    if (table == NULL) {
        return fail("create");
    }
    if (playback_unmute_note_mute(table, 0, 1, other) != 0) {
        return fail("generation zero must ignore mute");
    }
    playback_unmute_table_set_generation(table, 0, 5);
    if (playback_unmute_note_mute(table, 0, 0, other) != 0) {
        return fail("unmute event must not queue");
    }
    {
        unsigned char temporary[16];
        memset(temporary, 0x22, sizeof(temporary));
        if (playback_unmute_note_mute(table, 0, 1, temporary) != 1) {
            return fail("foreign mute must queue before the pointer is reused");
        }
        memset(temporary, 0x11, sizeof(temporary));
        if (playback_unmute_table_take_pending(table, 0) != 1) {
            return fail("context pointer was retained past the callback");
        }
    }
    if (playback_unmute_note_mute(table, 0, 1, context) != 0) {
        return fail("own context must not queue");
    }
    if (playback_unmute_note_mute(table, 0, 1, NULL) != 1) {
        return fail("foreign mute must queue");
    }
    if (playback_unmute_table_take_pending(table, 0) != 1 ||
            playback_unmute_table_take_pending(table, 0) != 0) {
        return fail("pending is one-shot");
    }
    playback_unmute_table_clear_generation(table, 0);
    if (playback_unmute_note_mute(table, 0, 1, other) != 0) {
        return fail("cleared generation must ignore mute");
    }
    playback_unmute_table_set_generation(table, 1, 9);
    playback_unmute_note_dead(table, 1);
    if (playback_unmute_table_take_dead(table, 1) != 1 ||
            playback_unmute_table_take_pending(table, 0) != 0) {
        return fail("dead flag is per slot");
    }
    if (playback_unmute_table_destroy(table) != 0) {
        return fail("idle table must free");
    }
    busy = playback_unmute_table_create(1, NULL, context);
    playback_unmute_table_debug_enter(busy);
    if (playback_unmute_table_destroy(busy) != 1) {
        return fail("in-flight callback must not free");
    }
    playback_unmute_table_debug_leave(busy);
    if (playback_unmute_table_destroy(busy) != 0) {
        return fail("destroy after callback must free");
    }
    printf(
        "PASS: portable callback logic only. sizeof(void*)=%zu. Not a Win64 WASAPI run.\n",
        sizeof(void *)
    );
    return 0;
}
#endif
