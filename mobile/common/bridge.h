/* SPDX-License-Identifier: MIT */
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* IPv4 tailnet endpoint. The caller owns EWRAM and calls frame on the core thread. */
int firered_configure(const char *host, unsigned port, const char *name, unsigned gender,
                      const char *identity_file);
void firered_disconnect(void);
void firered_suspend(void);
void firered_status(char *out, size_t capacity);
/* Service an existing socket while a menu pauses the CPU. Never touches RAM. */
void firered_idle(void);
/* Other trainers in this world, or -1 before the welcome packet. */
int firered_peer_count(void);
void firered_frame(uint8_t *ewram, size_t size);
void firered_reset(uint8_t *ewram, size_t size);

#ifdef __cplusplus
}
#endif
