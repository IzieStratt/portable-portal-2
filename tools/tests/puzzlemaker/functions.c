/* calls 39 of the Puzzle Maker's functions with made-up inputs and prints what each one did.
   functions.py runs this twice: around Valve's machine code, and around the translated C */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "functions.h"
#include "addresses.h"

/* each system's own versions differ in the last digit. only that both sides agree matters */
static double sine(double x) {
    x -= 6.283185307179586 * floor(x / 6.283185307179586 + .5);
    double term = x, sum = x;
    for (int i = 1; i < 14; i++)
        sum += term *= -x * x / (2 * i * (2 * i + 1));
    return sum;
}
static double cosine(double x) { return sine(x + 1.5707963267948966); }
static double arctangent(double y, double x) {
    if (x == 0 && y == 0)
        return 0;
    double l = sqrt(x * x + y * y), a = 0;
    for (int i = 0; i < 40; i++)
        a += (y / l) * cosine(a) - (x / l) * sine(a);
    return a;
}
typedef int (*hfn)(struct pm_call *);
static struct pm_outside vf[64];
static int nvf;
static uint32_t host_vfn(hfn f) {
    uint32_t va = PM_OUTSIDE + 16 * nvf;
    vf[nvf++].call = f;
    pm_outside_at(va);
    return va;
}
static uint32_t heap = PM_HEAP + 0x100;
uint32_t galloc(uint32_t n) {
    uint32_t p = heap;
    heap = (heap + n + 15) & ~15u;
    return p;
}
uint32_t gstr(const char *s) {
    uint32_t p = galloc(strlen(s) + 1);
    strcpy((char *)G(p), s);
    return p;
}
#define S(va) ((char *)G(va))
static float af(uint32_t v) {
    float f;
    memcpy(&f, &v, 4);
    return f;
}
static uint32_t fa(float f) {
    uint32_t v;
    memcpy(&v, &f, 4);
    return v;
}
#define H(n) static int n(struct pm_call *c)
H(h_new) {
    c->eax = galloc(c->args[0]);
    return 0;
}
H(h_del) { return 0; }
H(h_memmove) {
    memmove(G(c->args[0]), G(c->args[1]), c->args[2]);
    return 0;
}
H(h_memset) {
    memset(G(c->args[0]), c->args[1], c->args[2]);
    c->eax = c->args[0];
    return 0;
}
H(h_strlen) {
    c->eax = strlen(S(c->args[0]));
    return 0;
}
H(h_vecnorm) {
    float *v = (float *)G(c->args[0]);
    float l = sqrtf(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    float i = 1.f / (l + 1.1920929e-7f);
    v[0] *= i;
    v[1] *= i;
    v[2] *= i;
    c->st0 = l;
    c->returns = PM_ST0;
    return 0;
}
H(h_atof) {
    c->st0 = (float)atof(S(c->args[0]));
    c->returns = PM_ST0;
    return 0;
}
H(h_ceil) {
    double d;
    memcpy(&d, c->args, 8);
    c->st0 = ceil(d);
    c->returns = PM_ST0;
    return 0;
}
H(h_fmod) {
    /* the emulator that runs Wine on ARM loses the sign of zero in fmod */
    c->st0 = copysign(fmod(c->st1, c->st0), c->st1);
    c->returns = PM_ST0;
    return 0;
}
H(h_ftol) {
    int64_t v = (int64_t)c->st0;
    c->eax = (uint32_t)v;
    c->edx = (uint32_t)(v >> 32);
    return 0;
}
H(h_atan2) {
    c->xmm0d = arctangent(c->xmm0d, c->xmm1d);
    c->returns = PM_XMM_DOUBLE;
    return 0;
}
H(h_cosf) {
    c->xmm0f = cosine(c->xmm0f);
    c->returns = PM_XMM_FLOAT;
    return 0;
}
/* a guest argument list has 4-byte ints and pointers, so the host's vsnprintf cannot read it */
H(h_vsn) {
    char *o = S(c->args[0]);
    int n = c->args[1], k = 0;
    const char *f = S(c->args[2]);
    const uint32_t *v = (const uint32_t *)G(c->args[3]);
    while (*f && k < n - 1) {
        if (*f != '%') {
            o[k++] = *f++;
            continue;
        }
        char sp[16];
        int j = 0;
        do
            sp[j++] = *f;
        while (!strchr("dfsxug", *f++) || j == 1);
        sp[j] = 0;
        if (strchr("fg", sp[j - 1])) {
            double d;
            memcpy(&d, v, 8);
            v += 2;
            k += snprintf(o + k, n - k, sp, d);
        } else if (sp[j - 1] == 's')
            k += snprintf(o + k, n - k, sp, S(*v++));
        else
            k += snprintf(o + k, n - k, sp, *v++);
    }
    if (k > n - 1)
        k = n - 1;
    o[k] = 0;
    if (c->args[4])
        *G(c->args[4]) = 0;
    c->eax = k;
    return 0;
}
/* CUtlString: {char*mem,int alloc,int grow,int len} in guest memory */
static void sset(uint32_t t, const char *s) {
    int n = s ? strlen(s) : 0;
    uint32_t p = 0;
    if (n) {
        p = galloc(n + 1);
        strcpy(S(p), s);
    }
    G32(t) = p;
    G32(t + 4) = n ? n + 1 : 0;
    G32(t + 8) = 0;
    G32(t + 12) = n ? n + 1 : 0;
}
H(h_sdef) {
    sset(c->ecx, 0);
    c->eax = c->ecx;
    return 0;
}
H(h_sctor) {
    sset(c->ecx, c->args[0] ? S(c->args[0]) : 0);
    c->eax = c->ecx;
    return 1;
}
H(h_scopy) {
    uint32_t p = G32(c->args[0]);
    sset(c->ecx, p ? S(p) : 0);
    c->eax = c->ecx;
    return 1;
}
static uint32_t empty;
H(h_sget) {
    uint32_t p = G32(c->ecx);
    c->eax = p ? p : empty;
    return 0;
}
H(h_split) {
    uint32_t t = c->ecx;
    const char *s = S(c->args[0]), *sep = S(c->args[1]);
    uint32_t b = galloc(strlen(s) + 1);
    strcpy(S(b), s);
    uint32_t arr = galloc(64);
    int n = 0;
    char *p = S(b);
    while (1) {
        char *q = strstr(p, sep);
        if (q) {
            if (q > p) {
                *q = 0;
                G32(arr + 4 * n++) = b + (p - S(b));
            }
            p = q + strlen(sep);
        } else {
            if (*p)
                G32(arr + 4 * n++) = b + (p - S(b));
            break;
        }
    }
    G32(t) = arr;
    G32(t + 4) = 16;
    G32(t + 8) = 0;
    G32(t + 12) = n;
    G32(t + 16) = arr;
    G32(t + 20) = b;
    c->eax = t;
    return 2;
}
H(h_splitd) { return 0; }
H(m_alloc) {
    c->eax = galloc(c->args[0]);
    return 1;
}
H(m_realloc) {
    uint32_t p = galloc(c->args[1]);
    memcpy(G(p), G(c->args[0]), c->args[1]);
    c->eax = p;
    return 2;
}
H(m_free) { return 1; }
static const struct {
    const char *name;
    struct pm_outside outside;
} tab[] = {
    {"??2@YAPAXI@Z", {h_new, 0}},
    {"??3@YAXPAX@Z", {h_del, 0}},
    {"?_V_memmove@@YAXPAXPBXH@Z", {h_memmove, 0}},
    {"?_V_memcpy@@YAXPAXPBXH@Z", {h_memmove, 0}},
    {"_memset", {h_memset, 0}},
    {"_memcpy", {h_memmove, 0}},
    {"?_V_strlen@@YAHPBD@Z", {h_strlen, 0}},
    {"?VectorNormalize@@YAMAAVVector@@@Z", {h_vecnorm, 0}},
    {"?V_atof@@YAMPBD@Z", {h_atof, 0}},
    {"_ceil", {h_ceil, 0}},
    {"__CIfmod", {h_fmod, 2}},
    {"__ftol2_sse", {h_ftol, 1}},
    {"___libm_sse2_atan2", {h_atan2, 0}},
    {"___libm_sse2_cosf", {h_cosf, 0}},
    {"?V_vsnprintfRet@@YAHPADHPBD0PA_N@Z", {h_vsn, 0}},
    {"??0CUtlString@@QAE@XZ", {h_sdef, 0}},
    {"??0CUtlString@@QAE@PBD@Z", {h_sctor, 0}},
    {"??0CUtlString@@QAE@ABV0@@Z", {h_scopy, 0}},
    {"?Get@CUtlString@@QBEPBDXZ", {h_sget, 0}},
    {"?Get@CUtlString@@QAEPADXZ", {h_sget, 0}},
    {"??BCUtlString@@QBEPBDXZ", {h_sget, 0}},
    {"??0CSplitString@@QAE@PBD0@Z", {h_split, 0}},
    {"??1CSplitString@@QAE@XZ", {h_splitd, 0}},
    {"?FindKey@KeyValues@@QAEPAV1@PBD_N@Z", {kv_find, 0}},
    {"?GetFloat@KeyValues@@QAEMPBDM@Z", {kv_getf, 0}},
    {"?GetInt@KeyValues@@QAEHPBDH@Z", {kv_geti, 0}},
    {"?GetString@KeyValues@@QAEPBDPBD0@Z", {kv_gets, 0}},
    {"?SetFloat@KeyValues@@QAEXPBDM@Z", {kv_setf, 0}},
    {"?SetInt@KeyValues@@QAEXPBDH@Z", {kv_seti, 0}},
    {"?SetString@KeyValues@@QAEXPBD0@Z", {kv_sets, 0}},
    {"?SetName@KeyValues@@QAEXPBD@Z", {kv_setname, 0}},
};
const struct pm_outside *pm_find_outside(uint32_t va) {
    if (va >= PM_OUTSIDE && va < PM_OUTSIDE + 16 * nvf)
        return &vf[(va - PM_OUTSIDE) / 16];
    for (unsigned i = 0; i < sizeof imports / sizeof *imports; i++)
        for (unsigned j = 0; imports[i].va == va && j < sizeof tab / sizeof *tab; j++)
            if (!strcmp(tab[j].name, imports[i].name))
                return &tab[j].outside;
    fprintf(stderr, "a call to %x, which this test does not have\n", va);
    abort();
}

static uint64_t rs = 88172645463325252ull;
static uint32_t rnd(void) {
    rs ^= rs << 13;
    rs ^= rs >> 7;
    rs ^= rs << 17;
    return (uint32_t)(rs >> 16);
}
static float rf(float r) {
    static const float sp[] = {0, -0.f, 1, -1, .5f, -.5f, .25f, 64, -64, 128, 1e-5f, -1e-5f, .001f, 32, 1.5f, -2.5f};
    return rnd() % 4 == 0 ? sp[rnd() % 16] : ((int)(rnd() % 200001) - 100000) * r / 100000;
}
static uint32_t crc(const uint8_t *p, uint32_t n) {
    uint32_t c = ~0u;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++)
            c = c >> 1 ^ (0xEDB88320u & -(c & 1));
    }
    return ~c;
}
static uint32_t W = PM_HEAP; /* everything the callee may have changed: the library's data section and the heap */
static void end(const char *n, int i, struct pm_result r, int useeax, int st) {
    uint32_t hc = crc(G(W), heap - W);
    printf("%s %d", n, i);
    if (useeax == 1)
        printf(" eax=%08x", r.eax);
    if (useeax == 2)
        printf(" al=%02x", r.eax & 255);
    if (st)
        printf(" st0=%.17g", r.st0);
    printf(" heap=%08x data=%08x\n", hc, crc(G(DATA), 0x4000));
    heap = PM_HEAP + 0x100;
    memset(G(PM_HEAP), 0, 0x40000);
}
static uint32_t vec(float x, float y, float z) {
    uint32_t p = galloc(12);
    GF(p) = x;
    GF(p + 4) = y;
    GF(p + 8) = z;
    return p;
}
#define CALL(va, cx, st, ...) pm_enter(va, cx, st, sizeof((uint32_t[]){__VA_ARGS__}) / 4, (uint32_t[]){__VA_ARGS__})
static int nact;
H(a_del) {
    printf("  host: action %x deleted\n", c->ecx - PM_HEAP);
    return 1;
}
H(a_do) {
    printf("  host: action %x done\n", c->ecx - PM_HEAP);
    return 0;
}
H(r_rotate) {
    printf("  host: Rotate(%g, %g, %g, %g)\n", af(c->args[0]), af(c->args[1]), af(c->args[2]), af(c->args[3]));
    return 4;
}
static void axis(float *n) {
    int k = rnd() % 5;
    if (k < 3) {
        n[0] = n[1] = n[2] = 0;
        n[k] = rnd() & 1 ? 1 : -1;
    } else {
        float x = rf(1), y = rf(1), z = rf(1), l = sqrtf(x * x + y * y + z * z);
        if (l < .01f) {
            x = 0;
            y = 0;
            z = l = 1;
        }
        n[0] = x / l;
        n[1] = y / l;
        n[2] = z / l;
    }
}
int main(void) {
    pm_memory_init();
    pm_commit(BASE, SCRATCH + 0x1000 - BASE);
    pm_commit(PM_HEAP, 0x4000000);
    memcpy(G(BASE), pm_image, IMAGE_DATA);
    for (unsigned i = 0; i < sizeof imports / sizeof *imports; i++)
        pm_outside_at(imports[i].va);
    uint32_t mv = SCRATCH + 0x000, ga = SCRATCH + 0x100;
    for (int i = 0; i < 24; i++)
        G32(mv + 4 * i) = 0;
    G32(mv + 4) = host_vfn(m_alloc);
    G32(mv + 12) = host_vfn(m_realloc);
    G32(mv + 20) = host_vfn(m_free);
    G32(ga) = mv;
    G32(ga + 4) = ga;
    G32(IMP_MEMALLOC) = ga + 4;
    uint32_t rv = SCRATCH + 0x200;
    G32(rv + 0x8c) = host_vfn(r_rotate);
    G32(SCRATCH + 0x400) = rv;
    G32(SCRATCH + 0x410) = SCRATCH + 0x400;
    G32(GLSTATE) = SCRATCH + 0x410;
    uint32_t av0 = SCRATCH + 0x500;
    memcpy(G(av0), G(VT_MOVE), 36);
    G32(av0) = host_vfn(a_del);
    G32(av0 + 4) = host_vfn(a_do);
    empty = SCRATCH + 0x600;
    int N = 2000;
    struct pm_result r;
    for (int i = 0; i < N; i++) {
        uint32_t o = galloc(12);
        uint32_t v = i % 2 ? vec(rf(5000), rf(5000), rf(5000)) : vec(rf(8), rf(8), rf(8));
        r = CALL(F_TRUNC, 0, 0, o, v);
        end("ApproximateQVector3D_Truncate", i, r, 1, 0);
    }
    {
        static const uint32_t ex[] = {0x7f800000, 0xff800000, 0x7fc00000, 0x4f000000, 0xcf000000, 0x4effffff,
                                      0x7f7fffff, 1,          0x80000001, 0x4b000000, 0x4b000001, 0xcafffffe};
        for (int i = 0; i < 12; i++) {
            uint32_t o = galloc(12), v = galloc(12);
            for (int k = 0; k < 3; k++)
                G32(v + 4 * k) = ex[(i + k * 5) % 12];
            r = CALL(F_TRUNC, 0, 0, o, v);
            printf(" %x %x %x\n", G32(o), G32(o + 4), G32(o + 8));
            end("Truncate_extremes", i, r, 1, 0);
        }
    }
    for (int i = 0; i < N; i++) {
        float a[3], b[3];
        axis(a);
        axis(b);
        r = CALL(F_BASEW, 0, 0, vec(a[0], a[1], a[2]), fa(rf(2000)));
        if (r.eax) {
            uint32_t w = galloc(4);
            G32(w) = r.eax;
            end("BaseWindingForPlane", i, r, 1, 0);
        } else
            end("BaseWindingForPlane", i, r, 1, 0);
        memset(G(POOL), 0, 65 * 4);
        axis(a);
        uint32_t w = galloc(16), pts = galloc(12 * 40);
        int np = 3 + rnd() % 6;
        G32(w) = np;
        G32(w + 4) = pts;
        G32(w + 8) = np;
        for (int k = 0; k < np; k++) {
            float t = k * 6.2831853f / np;
            GF(pts + 12 * k) = roundf(100 * (float)cosine(t)) + rf(3);
            GF(pts + 12 * k + 4) = roundf(100 * (float)sine(t)) + rf(3);
            GF(pts + 12 * k + 8) = rf(40);
        }
        uint32_t pw = galloc(4);
        G32(pw) = w;
        r = CALL(F_CHOP, 0, 0, pw, vec(b[0], b[1], b[2]), fa(rf(120)), fa(i % 3 ? 0.1f : 0.01f));
        end("ChopWindingInPlace", i, r, 0, 0);
        memset(G(POOL), 0, 65 * 4);
    }
    for (int i = 0; i < N; i++) {
        uint32_t p = galloc(140);
        for (int k = 0; k < 34; k++)
            GF(p + 4 + 4 * (k % 33)) = rf(k < 12 ? 512 : 1024);
        r = CALL(F_NORMTEX, p, 0);
        end("NormalizeTextureShifts", i, r, 0, 0);
    }
    for (int i = 0; i < N; i++) {
        float a[3], b[3];
        axis(a);
        axis(b);
        r = CALL(F_ANGLES, 0, 0, vec(a[0], a[1], a[2]), vec(b[0], b[1], b[2]), galloc(12));
        end("QVectorAngles", i, r, 0, 0);
    }
    for (int i = 0; i < N; i++) {
        GD(CURTIME) = i * .037;
        r = CALL(F_PULSE, 0, 1);
        end("GetPulsingAlpha", i, r, 0, 1);
    }
    for (int i = 0; i < N; i++) {
        uint32_t v = galloc(12);
        G32(v) = rnd() % 360;
        G32(v + 4) = (rnd() % 8) * 90;
        G32(v + 8) = rnd() % 720 - 360;
        r = CALL(F_ROTATE, 0, 0, v);
        end("glRotateEulerAngles", i, r, 0, 0);
    }
    for (int i = 0; i < N; i++) {
        uint32_t fac = galloc(144);
        *G(fac + 140) = i % 7 == 0;
        int na = 1 + rnd() % 6;
        for (int k = 0; k < na; k++) {
            uint32_t a = galloc(92);
            G32(a) = av0;
            if (rnd() % 2)
                G32(a + 28) = 90;
            if (rnd() % 3 == 0)
                GF(a + 76) = (rnd() % 3) * .0075f;
            r = CALL(F_ADDACTION, fac, 0, a);
        }
        end("CActionFactory::AddAction", i, r, 0, 0);
    }
    for (int i = 0; i < N; i++) {
        uint32_t kv = kv_new("Item"), a = galloc(528), b = galloc(528);
        GF(a + 492) = (int)(rnd() % 2001 - 1000) / 8.f;
        GF(a + 496) = (int)(rnd() % 2001 - 1000) / 3.f;
        GF(a + 500) = rf(4);
        G32(a + 512) = rnd() % 3;
        GF(a + 520) = (rnd() % 4000) / 16.f;
        r = CALL(F_CATSAVE, a, 0, kv);
        kv_dump(kv);
        r = CALL(F_CATLOAD, b, 0, kv);
        printf("  loaded %.9g %.9g %.9g %u %.9g\n", GF(b + 492), GF(b + 496), GF(b + 500), G32(b + 512), GF(b + 520));
        end("CItemCatapult::Save+LoadExtraData", i, r, 0, 0);
        if (i < 64) {
            uint32_t e = kv_new("Item"), o = galloc(528);
            memset(G(o), 0x55, 528);
            r = CALL(F_CATLOAD, o, 0, e);
            end("CItemCatapult::LoadExtraData_missing_keys", i, r, 0, 0);
        }
    }
    for (int i = 0; i < 16; i++) {
        uint32_t kv = kv_new("portal2_puzzle");
        struct pm_call c;
        uint32_t a[2];
        c.ecx = kv;
        c.args = a;
        if (i & 1) {
            a[0] = gstr("TimeStamp");
            a[1] = gstr("0x4F0A");
            kv_sets(&c);
        }
        if (i & 2) {
            a[0] = gstr("UGCHandle");
            a[1] = gstr("77");
            kv_sets(&c);
        }
        if (i & 4) {
            a[0] = gstr("Version");
            a[1] = 10;
            kv_seti(&c);
        }
        r = CALL(F_VER10, 0, 0, kv);
        kv_dump(kv);
        end("UpdateVersionFrom10to11", i, r, 0, 0);
    }
    return 0;
}
