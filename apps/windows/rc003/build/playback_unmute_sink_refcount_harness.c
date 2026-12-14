/* Prove the callback block's real free contract.

   RegisterAudioSessionNotification AddRefs on success. destroy() drops only
   the creator reference. If that leaves a non-zero refcount it must not free,
   and a later destroy after the matching Release must free. The product calls
   destroy once, after Unregister. This file is not a Win64 WASAPI run.
*/
#include <stdio.h>
#include <string.h>

#include "playback_unmute_sink.c"

static int fail(const char *message) {
    fprintf(stderr, "refcount harness failed: %s\n", message);
    return 1;
}

int main(void) {
    unsigned char context[16];
    PlaybackUnmuteTable *table;
    PlaybackUnmuteSlot *slot;
    int first;
    int second;
    memset(context, 0x5A, sizeof(context));
    table = playback_unmute_table_create(1, NULL, context);
    if (table == NULL) {
        return fail("create");
    }
    slot = (PlaybackUnmuteSlot *)playback_unmute_table_slot(table, 0);
    if (slot == NULL || slot->refcount != 1) {
        return fail("creator refcount must start at 1");
    }
    slot->refcount += 1; /* session manager AddRef on successful Register */
    first = playback_unmute_table_destroy(table);
    if (first != 1) {
        fprintf(stderr, "first destroy returned %d; expected leak-while-held\n", first);
        return 1;
    }
    if (slot->refcount != 1) {
        return fail("system ref was dropped or the block was freed");
    }
    slot->refcount -= 1; /* UnregisterAudioSessionNotification Release */
    second = playback_unmute_table_destroy(table);
    if (second != 0) {
        fprintf(stderr, "second destroy returned %d; block still not freed\n", second);
        return 1;
    }
    printf("PASS: held ref keeps the block; Release then one later destroy frees. Not Win64 WASAPI.\n");
    return 0;
}
