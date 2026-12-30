#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "functions.h"
/* a small ordered name/value list that does what these functions need of Valve's KeyValues */
struct kv {
    char name[64], val[1200];
    int type;
    float f;
    int i;
    struct kv *sub, *next;
};
/* the library reads m_sValue at offset 4 itself */
#define KEYS (PM_HEAP + 0x1000000)
#define VALUES (PM_HEAP + 0x2000000)
static uint32_t shadow(int i, const char *val) {
    uint32_t p = KEYS + 64 * i, s = VALUES + 128 * i;
    G32(p + 4) = val ? s : 0;
    if (val)
        strncpy((char *)G(s), val, 127);
    return p;
}
static struct kv *H[1 << 17];
static int n;
static uint32_t put(struct kv *k) {
    if (!k)
        return 0;
    int i;
    for (i = n > 64 ? n - 64 : 0; i < n; i++)
        if (H[i] == k)
            break;
    if (i == n)
        H[n++] = k;
    return shadow(i, k->type ? 0 : k->val);
}
static struct kv *get(uint32_t h) { return H[(h - KEYS) / 64]; }
static struct kv *mk(const char *s) {
    struct kv *k = calloc(1, sizeof *k);
    strcpy(k->name, s);
    return k;
}
static struct kv *find(struct kv *k, const char *s, int c) {
    struct kv **p = &k->sub;
    for (; *p; p = &(*p)->next)
        if (!strcasecmp((*p)->name, s))
            return *p;
    return c ? *p = mk(s) : 0;
}
uint32_t kv_new(const char *s) { return put(mk(s)); }
void kv_dump(uint32_t h) {
    struct kv *k = get(h);
    printf("  kv %s:", k->name);
    for (k = k->sub; k; k = k->next) {
        if (k->type == 1)
            printf(" %s=f%.9g", k->name, k->f);
        else if (k->type == 2)
            printf(" %s=i%d", k->name, k->i);
        else
            printf(" %s=\"%s\"", k->name, k->val);
    }
    puts("");
}
#define N(i) ((char *)G(c->args[i]))
int kv_find(struct pm_call *c) {
    c->eax = put(find(get(c->ecx), N(0), c->args[1] & 255));
    return 2;
}
int kv_getf(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 0);
    float d;
    memcpy(&d, &c->args[1], 4);
    c->st0 = !k ? d : k->type == 1 ? k->f : k->type == 2 ? k->i : (float)atof(k->val);
    c->returns = PM_ST0;
    return 2;
}
int kv_geti(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 0);
    c->eax = !k ? c->args[1] : k->type == 1 ? (int)k->f : k->type == 2 ? k->i : atoi(k->val);
    return 2;
}
int kv_gets(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 0);
    c->eax = k && !k->type ? gstr(k->val) : c->args[1];
    return 2;
}
int kv_setf(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 1);
    memcpy(&k->f, &c->args[1], 4);
    k->type = 1;
    return 2;
}
int kv_seti(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 1);
    k->i = c->args[1];
    k->type = 2;
    return 2;
}
int kv_sets(struct pm_call *c) {
    struct kv *k = find(get(c->ecx), N(0), 1);
    strcpy(k->val, N(1));
    k->type = 0;
    return 2;
}
int kv_setname(struct pm_call *c) {
    strcpy(get(c->ecx)->name, N(0));
    return 1;
}
