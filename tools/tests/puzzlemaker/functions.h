#pragma once
#include "memory.h"
#define GF(va) (*(float *)G(va))
#define GD(va) (*(double *)G(va))
extern const uint32_t pm_image[];
/* says that the library may call this address, which has no code */
void pm_outside_at(uint32_t va);
uint32_t gstr(const char *s);
uint32_t kv_new(const char *name);
void kv_dump(uint32_t h);
int kv_find(struct pm_call *), kv_getf(struct pm_call *), kv_geti(struct pm_call *), kv_gets(struct pm_call *),
    kv_setf(struct pm_call *), kv_seti(struct pm_call *), kv_sets(struct pm_call *), kv_setname(struct pm_call *);
