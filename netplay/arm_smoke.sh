#!/usr/bin/env bash
# Cross-compile the FireRed multiplayer C integration for ARM7TDMI and verify
# the mailbox's EWRAM section layout without requiring the full devkitARM SDK.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for tool in clang ld.lld nm; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Required tool not found: $tool" >&2
        exit 2
    fi
done

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
mkdir -p "$TMP_DIR/include"
cat > "$TMP_DIR/include/string.h" <<'HEADER'
#ifndef _FIRERED_NETPLAY_SMOKE_STRING_H
#define _FIRERED_NETPLAY_SMOKE_STRING_H
#include <stddef.h>
void *memcpy(void *, const void *, size_t);
void *memmove(void *, const void *, size_t);
void *memset(void *, int, size_t);
int memcmp(const void *, const void *, size_t);
size_t strlen(const char *);
char *strcpy(char *, const char *);
char *strncpy(char *, const char *, size_t);
#endif
HEADER

COMMON_FLAGS=(
    --target=arm-none-eabi -mcpu=arm7tdmi -mthumb -O2
    -mabi=apcs-gnu -mtune=arm7tdmi -march=armv4t
    -std=gnu11 -DFIRERED -DENGLISH -DMODERN=1
    -Wno-pointer-to-int-cast -Wno-pointer-sign
    -Wno-logical-not-parentheses -Wno-unknown-warning-option
    -isystem "$TMP_DIR/include" -iquote "$ROOT/include"
)

for source in src/netplay.c src/overworld.c; do
    object="$TMP_DIR/$(basename "${source%.c}").o"
    echo "ARM7TDMI compile: $source"
    clang "${COMMON_FLAGS[@]}" -c "$ROOT/$source" -o "$object"
done

cat > "$TMP_DIR/mailbox.ld" <<'LINKER'
ENTRY(Netplay_Init)
SECTIONS
{
    .ewram_data 0x0201C000 (NOLOAD) : { *(ewram_data) }
    .bss 0x03000000 (NOLOAD) : { *(.bss*) *(COMMON) }
    .text 0x08000000 : { *(.text*) }
    .rodata : { *(.rodata*) }
    .ARM.exidx : { *(.ARM.exidx*) }
}
LINKER

ld.lld --unresolved-symbols=ignore-all \
    -Map="$TMP_DIR/mailbox.map" \
    -T "$TMP_DIR/mailbox.ld" \
    -o "$TMP_DIR/mailbox.elf" "$TMP_DIR/netplay.o"

SYMBOL_LINE="$(nm -S "$TMP_DIR/mailbox.elf" | awk '$4 == "gNetplayMailbox" { print $1, $2, $4 }')"
EXPECTED="0201c000 00000034 gNetplayMailbox"
if [[ "$SYMBOL_LINE" != "$EXPECTED" ]]; then
    echo "Unexpected mailbox symbol layout:" >&2
    echo "  got:      $SYMBOL_LINE" >&2
    echo "  expected: $EXPECTED" >&2
    exit 1
fi

echo "Mailbox link smoke test passed: gNetplayMailbox @ 0x0201C000, size 52 bytes."
echo "Both modified C translation units compiled to ARM EABI object files."
