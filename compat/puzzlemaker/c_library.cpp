#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <wchar.h>
#include "host.h"
#include "tier0/platform.h"
#include "tier1/strtools.h"
#include "mathlib/vmatrix.h"
#include "vstdlib/random.h"
/* the library's argument lists have 4-byte pointers and 2-byte wide characters, so the host's printf cannot read them */
int PM_Format(char *out, int n, const char *f, const uint32_t *v) {
    int k = 0;
    auto put = [&](char ch) { if (k < n - 1) out[k] = ch; k++; };
    while (*f) {
        if (*f != '%') {
            put(*f++);
            continue;
        }
        char sp[40], buf[512];
        int j = 0;
        bool wide = false, big = false;
        sp[j++] = *f++;
        while (*f && !isalpha((unsigned char)*f) && *f != '%') {
            if (*f == '*')
                j += sprintf(sp + j, "%d", (int)*v++), f++;
            else
                sp[j++] = *f++;
        }
        while (*f == 'l' || *f == 'h' || *f == 'I') {
            if (*f == 'I' || (*f == 'l' && f[1] == 'l'))
                big = true, f += *f == 'I' ? 2 : 1;
            else if (*f == 'l')
                wide = true;
            f++;
        }
        char t = *f++;
        if (big)
            sp[j++] = 'l', sp[j++] = 'l';
        sp[j++] = t;
        sp[j] = 0;
        const char *r = buf;
        if (strchr("eEfgG", t)) {
            snprintf(buf, sizeof buf, sp, DoubleArg(v));
            v += 2;
        } else if (t == 's' && !wide)
            r = *v ? S(*v) : "(null)", v++;
        else if (t == '%')
            strcpy(buf, "%");
        else if (strchr("diuxXc", t)) {
            if (big)
                snprintf(buf, sizeof buf, sp, *(const int64_t *)v), v += 2;
            else
                snprintf(buf, sizeof buf, sp, *v++);
        } else {
            Error("Puzzle Maker: unknown format %s\n", sp);
        }
        if (t == 's' && j > 2) {
            std::string s(1 << 16, 0);
            snprintf(&s[0], s.size(), sp, r);
            for (r = s.c_str(); *r; r++)
                put(*r);
        } else
            for (; *r; r++)
                put(*r);
    }
    if (n > 0)
        out[k < n ? k : n - 1] = 0;
    return k;
}
FN("??2@YAPAXI@Z") { c->eax = PM_Alloc(A(0)); return 0; }
FN("??3@YAXPAX@Z") { PM_Free(A(0)); return 0; }
FN("_memcpy") { memmove(G(A(0)), G(A(1)), A(2)); c->eax = A(0); return 0; }
FN("_memset") { memset(G(A(0)), A(1), A(2)); c->eax = A(0); return 0; }
FN("?_V_memcpy@@YAXPAXPBXH@Z") { memmove(G(A(0)), G(A(1)), A(2)); return 0; }
FN("?_V_memmove@@YAXPAXPBXH@Z") { memmove(G(A(0)), G(A(1)), A(2)); return 0; }
FN("?_V_memset@@YAXPAXHH@Z") { memset(G(A(0)), A(1), A(2)); return 0; }
FN("_atexit") { c->eax = 0; return 0; }
FN("__time64") { RETURN_64(time(0)); return 0; }
FN("__chkstk") { return -(int)(c->eax_in / 4) ; }
FN("__ftol2", 1) { RETURN_64((int64_t)c->st0); return 0; }
FN("__ftol2_sse", 1) { RETURN_64((int64_t)c->st0); return 0; }
FN("_ceil") { RETURN_FLOAT(ceil(DoubleArg(c->args))); return 0; }
FN("_floor") { RETURN_FLOAT(floor(DoubleArg(c->args))); return 0; }
FN("__CIfmod", 2) { RETURN_FLOAT(fmod(c->st1, c->st0)); return 0; }
FN("__CIpow", 2) { RETURN_FLOAT(pow(c->st1, c->st0)); return 0; }
FN("__CIacos", 1) { RETURN_FLOAT(acos(c->st0)); return 0; }
#define SSEF(n, e) FN(n) { c->xmm0f = e; c->returns = PM_XMM_FLOAT; return 0; }
#define SSED(n, e) FN(n) { c->xmm0d = e; c->returns = PM_XMM_DOUBLE; return 0; }
SSEF("___libm_sse2_acosf", acosf(c->xmm0f))
SSEF("___libm_sse2_cosf", cosf(c->xmm0f))
SSEF("___libm_sse2_sinf", sinf(c->xmm0f))
SSEF("___libm_sse2_tanf", tanf(c->xmm0f))
SSEF("___libm_sse2_expf", expf(c->xmm0f))
SSEF("___libm_sse2_powf", powf(c->xmm0f, c->xmm1f))
SSED("___libm_sse2_atan2", atan2(c->xmm0d, c->xmm1d))
SSED("___libm_sse2_cos", cos(c->xmm0d))
SSED("___libm_sse2_sin", sin(c->xmm0d))
SSED("___libm_sse2_tan", tan(c->xmm0d))
static uint32_t seed = 1;
FN("_srand") { seed = A(0); return 0; }
FN("_rand") { seed = seed * 214013u + 2531011u; c->eax = (seed >> 16) & 0x7fff; return 0; }
FN("__imp__RandomInt") { c->eax = RandomInt(A(0), A(1)); return 0; }
FN("_strtod") { char *e; RETURN_FLOAT(strtod(S(A(0)), &e)); if (A(1)) G32(A(1)) = A(0) + (e - S(A(0))); return 0; }
FN("_strtol") { char *e; c->eax = (uint32_t)strtol(S(A(0)), &e, A(2)); if (A(1)) G32(A(1)) = A(0) + (e - S(A(0))); return 0; }
FN("_sscanf") {
    void *p[12];
    for (int i = 0; i < 12; i++)
        p[i] = G(A(i + 2));
    c->eax = sscanf(S(A(0)), S(A(1)), p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7], p[8], p[9], p[10], p[11]);
    return 0;
}
/* the order of equal elements depends on the algorithm, so this follows Microsoft's: insertion by maximum up to 8, else median of three */
static int cmp(uint32_t f, uint32_t a, uint32_t b) { return (int)PM_Call(f, 0, 2, a, b); }
static void swp(uint32_t a, uint32_t b, uint32_t w) {
    if (a != b)
        for (uint8_t *p = G(a), *q = G(b); w--; p++, q++) {
            uint8_t t = *p;
            *p = *q;
            *q = t;
        }
}
FN("_qsort") {
    uint32_t w = A(2), f = A(3), los[30], his[30];
    int sp = 0;
    if (A(1) < 2 || !w)
        return 0;
    uint32_t lo = A(0), hi = lo + w * (A(1) - 1);
    for (;;) {
        uint32_t size = (hi - lo) / w + 1;
        if (size <= 8) {
            for (; hi > lo; hi -= w) {
                uint32_t mx = lo;
                for (uint32_t p = lo + w; p <= hi; p += w)
                    if (cmp(f, p, mx) > 0)
                        mx = p;
                swp(mx, hi, w);
            }
        } else {
            uint32_t mid = lo + size / 2 * w;
            if (cmp(f, lo, mid) > 0) swp(lo, mid, w);
            if (cmp(f, lo, hi) > 0) swp(lo, hi, w);
            if (cmp(f, mid, hi) > 0) swp(mid, hi, w);
            uint32_t l = lo, h = hi;
            for (;;) {
                if (mid > l) do l += w; while (l < mid && cmp(f, l, mid) <= 0);
                if (mid <= l) do l += w; while (l <= hi && cmp(f, l, mid) <= 0);
                do h -= w; while (h > mid && cmp(f, h, mid) > 0);
                if (h < l) break;
                swp(l, h, w);
                if (mid == h) mid = l;
            }
            h += w;
            if (mid < h) do h -= w; while (h > mid && cmp(f, h, mid) == 0);
            if (mid >= h) do h -= w; while (h > lo && cmp(f, h, mid) == 0);
            if (h - lo >= hi - l) {
                if (lo < h) los[sp] = lo, his[sp++] = h;
                if (l < hi) { lo = l; continue; }
            } else {
                if (l < hi) los[sp] = l, his[sp++] = hi;
                if (lo < h) { hi = h; continue; }
            }
        }
        if (!sp--)
            return 0;
        lo = los[sp];
        hi = his[sp];
    }
}
/* Microsoft's 32-bit class records: vtable[-1] -> locator {_, offset, _, type, hierarchy {_, _, count, bases}} */
FN("___RTDynamicCast") {
    c->eax = 0;
    if (!A(0))
        return 0;
    uint32_t col = G32(G32(A(0)) - 4), whole = A(0) - G32(col + 4), h = G32(col + 16);
    for (uint32_t i = 0; i < G32(h + 8); i++) {
        uint32_t b = G32(G32(h + 12) + 4 * i);
        if (!strcmp(S(G32(b) + 8), S(A(3) + 8))) {
            c->eax = whole + G32(b + 8);
            break;
        }
    }
    return 0;
}
FN("?V_snprintf@@YAHPADHPBDZZ") { c->eax = PM_Format(S(A(0)), A(1), S(A(2)), c->args + 3); return 0; }
FN("?V_vsnprintfRet@@YAHPADHPBD0PA_N@Z") {
    int n = PM_Format(S(A(0)), A(1), S(A(2)), (uint32_t *)G(A(3)));
    if (A(4)) *G(A(4)) = n >= (int)A(1);
    c->eax = n >= (int)A(1) ? A(1) - 1 : n;
    return 0;
}
static std::string Text(pm_call *c) {
    char b[4096];
    PM_Format(b, sizeof b, S(A(0)), c->args + 1);
    return b;
}
FN("__imp__Msg") { Msg("%s", Text(c).c_str()); return 0; }
FN("__imp__Warning") { Warning("%s", Text(c).c_str()); return 0; }
FN("__imp__Error") { Error("%s", Text(c).c_str()); return 0; }
FN("__imp__Plat_FloatTime") { RETURN_FLOAT(Plat_FloatTime()); return 0; }
FN("__imp__Plat_IsInDebugSession") { c->eax = 0; return 0; }
FN("__imp__ThreadInterlockedAssignIf64") {
    uint64_t want, was = *(uint64_t *)G(A(0));
    memcpy(&want, c->args + 3, 8);
    c->eax = was == want;
    if (was == want) memcpy(G(A(0)), c->args + 1, 8);
    return 0;
}
/* plain strings and float vectors look the same on both sides, so the repository's own functions take them in place */
#define PTR(r, base) (c->eax = (r) ? (uint32_t)((const char *)(r) - S(base)) + (base) : 0)
FN("?V_ExtractFilePath@@YA_NPBDPADH@Z") { c->eax = V_ExtractFilePath(S(A(0)), S(A(1)), A(2)); return 0; }
FN("?V_FileBase@@YAXPBDPADH@Z") { V_FileBase(S(A(0)), S(A(1)), A(2)); return 0; }
FN("?V_FixSlashes@@YAXPADD@Z") { V_FixSlashes(S(A(0)), (char)A(1)); return 0; }
FN("?V_GetCurrentDirectory@@YA_NPADH@Z") { c->eax = V_GetCurrentDirectory(S(A(0)), A(1)); return 0; }
FN("?V_GetFileExtension@@YAPBDPBD@Z") { PTR(V_GetFileExtension(S(A(0))), A(0)); return 0; }
FN("?V_MakeAbsolutePath@@YAXPADHPBD1@Z") { V_MakeAbsolutePath(S(A(0)), A(1), S(A(2)), SN(A(3))); return 0; }
FN("?V_StrSubst@@YA_NPBD00PADH_N@Z") { c->eax = V_StrSubst(S(A(0)), S(A(1)), S(A(2)), S(A(3)), A(4), A(5) & 255); return 0; }
FN("?V_StripTrailingSlash@@YAXPAD@Z") { V_StripTrailingSlash(S(A(0))); return 0; }
FN("?V_atof@@YAMPBD@Z") { RETURN_FLOAT(V_atof(S(A(0)))); return 0; }
FN("?V_atoi@@YAHPBD@Z") { c->eax = V_atoi(S(A(0))); return 0; }
FN("?V_stristr@@YAPBDPBD0@Z") { PTR(V_stristr(S(A(0)), S(A(1))), A(0)); return 0; }
FN("?V_strncpy@@YAXPADPBDH@Z") { V_strncpy(S(A(0)), S(A(1)), A(2)); return 0; }
FN("?_V_stricmp@@YAHPBD0@Z") { c->eax = V_stricmp(S(A(0)), S(A(1))); return 0; }
FN("?_V_strlen@@YAHPBD@Z") { c->eax = strlen(S(A(0))); return 0; }
FN("?_V_strlower@@YAPADPAD@Z") { V_strlower(S(A(0))); c->eax = A(0); return 0; }
FN("?_V_strrchr@@YAPADPBDD@Z") { PTR(strrchr(S(A(0)), (char)A(1)), A(0)); return 0; }
FN("?_V_strstr@@YAPADPBD0@Z") { PTR(strstr(S(A(0)), S(A(1))), A(0)); return 0; }
#define W(va) ((uint16_t *)G(va))
static int wlen(uint32_t p) { int n = 0; while (W(p)[n]) n++; return n; }
FN("?_V_wcslen@@YAHPB_W@Z") { c->eax = wlen(A(0)); return 0; }
FN("?V_strtowcs@@YAXPBDHPA_WH@Z") {
    int n = 0, m = A(3) / 2;
    for (const uint8_t *s = G(A(0)); *s && n < m - 1; s++) W(A(2))[n++] = *s;
    if (m > 0) W(A(2))[n] = 0;
    return 0;
}
FN("?V_wcsncpy@@YAXPA_WPB_WH@Z") {
    int n = 0, m = A(2) / 2;
    for (; n < m - 1 && W(A(1))[n]; n++) W(A(0))[n] = W(A(1))[n];
    if (m > 0) W(A(0))[n] = 0;
    return 0;
}
FN("?V_wcsncat@@YAPA_WPA_WPB_WHH@Z") {
    int n = wlen(A(0)), m = A(2) / 2, left = A(3);
    for (const uint16_t *s = W(A(1)); *s && n < m - 1 && left != 0; left--) W(A(0))[n++] = *s++;
    W(A(0))[n] = 0; c->eax = A(0);
    return 0;
}
FN("?VectorNormalize@@YAMAAVVector@@@Z") { RETURN_FLOAT(VectorNormalize(*(Vector *)G(A(0)))); return 0; }
#define M(i) (*(VMatrix *)G(A(i)))
#define V(i) (*(Vector *)G(A(i)))
FN("?BasisToQuaternion@@YAXABVVector@@00AAVQuaternion@@@Z") { BasisToQuaternion(V(0), V(1), V(2), *(Quaternion *)G(A(3))); return 0; }
FN("?MatrixBuildRotationAboutAxis@@YAXAAVVMatrix@@ABVVector@@M@Z") { MatrixBuildRotationAboutAxis(M(0), V(1), FARG(2)); return 0; }
FN("?MatrixBuildTranslation@@YAXAAVVMatrix@@ABVVector@@@Z") { MatrixBuildTranslation(M(0), V(1)); return 0; }
FN("?MatrixMultiply@@YAXABVVMatrix@@0AAV1@@Z") { MatrixMultiply(M(0), M(1), M(2)); return 0; }
FN("?MatrixSetIdentity@@YAXAAVVMatrix@@@Z") { MatrixSetIdentity(M(0)); return 0; }
FN("?MatrixToAngles@@YAXABVVMatrix@@AAVQAngle@@@Z") { MatrixToAngles(M(0), *(QAngle *)G(A(1))); return 0; }
FN("?SetIdentityMatrix@@YAXAAUmatrix3x4_t@@@Z") { SetIdentityMatrix(*(matrix3x4_t *)G(A(0))); return 0; }
FN("??4VMatrix@@QAEAAV0@ABV0@@Z") { memmove(G(c->ecx), G(A(0)), 64); c->eax = c->ecx; return 1; }
FN("?InverseGeneral@VMatrix@@QBE_NAAV1@@Z") { c->eax = ((VMatrix *)G(c->ecx))->InverseGeneral(M(0)); return 1; }
