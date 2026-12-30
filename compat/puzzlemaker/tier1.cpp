#include <stdio.h>
#include <stdlib.h>
#include <string>
#include <unordered_map>
#include "host.h"
#include "filesystem.h"
#include "tier1/keyvalues.h"
#include "tier1/utlbuffer.h"
#include "tier1/strtools.h"
/* CUtlString in the library's layout: {data, allocated, grow, used}, where used counts the final zero */
struct GStr { uint32_t p, alloc; int32_t grow; int32_t n; };
#define STR(va) ((GStr *)G(va))
static void slen(uint32_t s, int n) {
    if (n > (int)STR(s)->alloc) {
        uint32_t p = PM_Realloc(STR(s)->p, n);
        STR(s)->p = p;
        STR(s)->alloc = n;
    }
    STR(s)->n = n;
}
void PM_SetString(uint32_t s, const char *v) {
    std::string t(v ? v : "");
    slen(s, v ? t.size() + 1 : 0);
    if (v) memcpy(G(STR(s)->p), t.c_str(), t.size() + 1);
}
const char *PM_GetString(uint32_t s) { return STR(s)->n ? S(STR(s)->p) : ""; }
static void snew(uint32_t s) { memset(G(s), 0, sizeof(GStr)); }
static uint32_t empty() {
    static uint32_t e;
    if (!e) *S(e = PM_Alloc(4)) = 0;
    return e;
}
#define RETSELF(n) return c->eax = SELF, n
FN("??0CUtlString@@QAE@XZ") { snew(SELF); RETSELF(0); }
FN("??0CUtlString@@QAE@PBD@Z") { snew(SELF); PM_SetString(SELF, SN(A(0))); RETSELF(1); }
FN("??0CUtlString@@QAE@ABV0@@Z") { snew(SELF); PM_SetString(SELF, PM_GetString(A(0))); RETSELF(1); }
FN("??4CUtlString@@QAEAAV0@ABV0@@Z") { if (A(0) != SELF) { if (STR(A(0))->n) PM_SetString(SELF, PM_GetString(A(0))); else slen(SELF, 0); } RETSELF(1); }
FN("??4CUtlString@@QAEAAV0@PBD@Z") { PM_SetString(SELF, SN(A(0))); RETSELF(1); }
FN("?Set@CUtlString@@QAEXPBD@Z") { PM_SetString(SELF, SN(A(0))); return 1; }
FN("??8CUtlString@@QBE_NABV0@@Z") { c->eax = STR(SELF)->n == STR(A(0))->n && !strcmp(PM_GetString(SELF), PM_GetString(A(0))); return 1; }
FN("??8CUtlString@@QBE_NPBD@Z") { c->eax = !strcmp(PM_GetString(SELF), S(A(0))); return 1; }
static int cget(pm_call *c) { c->eax = STR(SELF)->n ? STR(SELF)->p : empty(); return 0; }
static Adapter r_cget("?Get@CUtlString@@QBEPBDXZ", cget), r_op("??BCUtlString@@QBEPBDXZ", cget);
FN("?Get@CUtlString@@QAEPADXZ") { if (!STR(SELF)->n) PM_SetString(SELF, ""); c->eax = STR(SELF)->p; return 0; }
FN("?Length@CUtlString@@QBEHXZ") { c->eax = STR(SELF)->n ? STR(SELF)->n - 1 : 0; return 0; }
FN("?SetLength@CUtlString@@QAEXH@Z") { slen(SELF, (int)A(0) > 0 ? A(0) + 1 : 0); return 1; }
static void sadd(uint32_t s, const std::string &t) {
    int old = STR(s)->n ? STR(s)->n - 1 : 0;
    slen(s, old + t.size() + 1);
    memcpy(G(STR(s)->p + old), t.c_str(), t.size() + 1);
}
FN("??HCUtlString@@QBE?AV0@PBD@Z") { snew(A(0)); PM_SetString(A(0), (std::string(PM_GetString(SELF)) + S(A(1))).c_str()); c->eax = A(0); return 2; }
FN("??YCUtlString@@QAEAAV0@ABV0@@Z") { sadd(SELF, PM_GetString(A(0))); RETSELF(1); }
FN("??YCUtlString@@QAEAAV0@PBD@Z") { sadd(SELF, S(A(0))); RETSELF(1); }
FN("??YCUtlString@@QAEAAV0@D@Z") { sadd(SELF, std::string(1, (char)A(0))); RETSELF(1); }
FN("?Append@CUtlString@@QAEXPBD@Z") { sadd(SELF, S(A(0))); return 1; }
FN("?StripTrailingSlash@CUtlString@@QAEXXZ") { int n = STR(SELF)->n - 1; if (n > 0 && strchr("/\\", PM_GetString(SELF)[n - 1])) { slen(SELF, n); *S(STR(SELF)->p + n - 1) = 0; } return 0; }
FN("?Replace@CUtlString@@QBE?AV1@DD@Z") {
    std::string t = PM_GetString(SELF);
    for (char &x : t) if (x == (char)A(1)) x = (char)A(2);
    snew(A(0)); PM_SetString(A(0), t.c_str()); c->eax = A(0); return 3;
}
FN("?Format@CUtlString@@QAAHPBDZZ") {
    int n = PM_Format(0, 0, S(A(1)), c->args + 2);
    std::string t(n + 1, 0);
    PM_Format(&t[0], n + 1, S(A(1)), c->args + 2);
    PM_SetString(A(0), t.c_str()); c->eax = n; return 0;
}
FN("??0CSplitString@@QAE@PBD0@Z") {
    uint32_t *v = (uint32_t *)G(SELF);
    uint32_t p = PM_Alloc(strlen(S(A(0))) + 1), sep = strlen(S(A(1))), list = 0, n = 0;
    strcpy(S(p), S(A(0)));
    char *b = S(p), *at = b;
    /* tier1 keeps empty pieces between separators, but not one at the end */
    for (;;) {
        char *e = strstr(at, S(A(1)));
        if (!e && !*at) break;
        list = PM_Realloc(list, 4 * (n + 1));
        G32(list + 4 * n++) = p + (at - b);
        if (!e) break;
        *e = 0;
        at = e + sep;
    }
    v[0] = list; v[1] = n; v[2] = 0; v[3] = n; v[4] = list; v[5] = p; RETSELF(2);
}
FN("??1CSplitString@@QAE@XZ") { uint32_t *v = (uint32_t *)G(SELF); PM_Free(v[0]); PM_Free(v[5]); return 0; }

/* CUtlBuffer in the library's layout */
struct GBuf { uint32_t p; int32_t alloc, grow, get, put; uint8_t err, flags, res, pad; int32_t tab, maxput, off; uint32_t f1, f2, swap; };
#define BUF(va) ((GBuf *)G(va))
static bool canput(uint32_t s, int n) {
    GBuf *b = BUF(s);
    if ((b->err & 1) || (b->flags & 8)) return false;
    if (b->alloc < b->put - b->off + n) {
        if (b->grow < 0) { if (!(b->flags & 2)) { b->err |= 1; return false; } uint32_t q = PM_Alloc(b->alloc); memcpy(G(q), G(b->p), b->alloc); b->p = q; b->grow = 0; }
        int want = b->alloc ? b->alloc : 32;
        while (want < b->put - b->off + n) want *= 2;
        b->p = PM_Realloc(b->p, want);
        b->alloc = want;
    }
    return true;
}
static void term(uint32_t s, int put) {
    GBuf *b = BUF(s);
    if (put <= b->maxput) return;
    if (!(b->flags & 8) && !(b->err & 1) && canput(s, 1)) *G(b->p + put - b->off) = 0;
    b->maxput = put;
}
static bool canget(uint32_t s, int n) {
    GBuf *b = BUF(s);
    if (b->err & 2) return false;
    if (b->maxput < b->get + n || b->get < b->off || b->alloc < b->get - b->off + n) { b->err |= 2; return false; }
    return true;
}
static void bput(uint32_t s, const void *m, int n) {
    if (n && canput(s, n)) { memcpy(G(BUF(s)->p + BUF(s)->put - BUF(s)->off), m, n); BUF(s)->put += n; term(s, BUF(s)->put); }
}
FN("??0CUtlBuffer@@QAE@HHH@Z") {
    GBuf *b = BUF(SELF);
    memset(b, 0, sizeof *b);
    b->grow = A(0); b->alloc = A(1); b->flags = A(2);
    if (b->alloc) b->p = PM_Alloc(b->alloc);
    if (b->alloc && !(b->flags & 8)) { b->maxput = -1; term(SELF, 0); }
    RETSELF(3);
}
FN("?AddNullTermination@CUtlBuffer@@IAEXH@Z") { term(SELF, A(0)); return 1; }
FN("?CheckPut@CUtlBuffer@@IAE_NH@Z") { c->eax = canput(SELF, A(0)); return 1; }
FN("?CheckGet@CUtlBuffer@@IAE_NH@Z") { c->eax = canget(SELF, A(0)); return 1; }
FN("?CheckArbitraryPeekGet@CUtlBuffer@@IAE_NHAAH@Z") {
    GBuf *b = BUF(SELF); int off = A(0), &inc = *(int *)G(A(1)), left = b->maxput - b->get;
    if (off >= left) { inc = 0; c->eax = 0; return 2; }
    if (off + inc > left) inc = left - off;
    c->eax = inc != 0; return 2;
}
FN("?Put@CUtlBuffer@@QAEXPBXH@Z") { bput(SELF, G(A(0)), A(1)); return 2; }
FN("?SeekPut@CUtlBuffer@@QAEXW4SeekType_t@1@H@Z") { GBuf *b = BUF(SELF); int n = (int)A(1); b->put = A(0) == 0 ? n : A(0) == 1 ? b->put + n : b->maxput - n; term(SELF, b->put); return 2; }
FN("?SeekGet@CUtlBuffer@@QAEXW4SeekType_t@1@H@Z") { GBuf *b = BUF(SELF); int n = (int)A(1); b->get = A(0) == 0 ? n : A(0) == 1 ? b->get + n : b->maxput - n; if (b->get > b->maxput) b->err |= 2; else b->err &= ~2; return 2; }
FN("?SetBufferType@CUtlBuffer@@QAEX_N0@Z") { GBuf *b = BUF(SELF); b->flags = (b->flags & ~5) | (BOOLARG(0) ? 1 : 0) | (BOOLARG(1) ? 4 : 0); return 2; }

/* the library holds a 32-bit handle to a 64-bit KeyValues, with a copy of m_sValue at offset 4 for its inlined reads */
struct Node { KeyValues *k; uint32_t name; };
static std::unordered_map<uint32_t, Node> nodes;
static std::unordered_map<KeyValues *, uint32_t> handles;
static void sync(uint32_t h, KeyValues *k) {
    if (k->GetDataType() == KeyValues::TYPE_STRING) G32(h + 4) = PM_String(G32(h + 4), k->GetString());
}
static uint32_t slot() { uint32_t h = PM_Alloc(48); memset(G(h), 0, 48); return h; }
uint32_t PM_KeyValues(KeyValues *k) {
    if (!k) return 0;
    uint32_t &h = handles[k];
    if (!h) nodes[h = slot()] = Node{k, 0};
    sync(h, k);
    return h;
}
KeyValues *PM_HostKeyValues(uint32_t h) {
    if (!h) return 0;
    auto i = nodes.find(h);
    if (i == nodes.end()) Error("Puzzle Maker: %x is not a KeyValues\n", h);
    return i->second.k;
}
void PM_ForgetKeyValues(KeyValues *k) {
    if (!k) return;
    for (KeyValues *s = k->GetFirstSubKey(); s; s = s->GetNextKey()) PM_ForgetKeyValues(s);
    auto i = handles.find(k);
    if (i == handles.end()) return;
    PM_Free(nodes[i->second].name); PM_Free(G32(i->second + 4)); PM_Free(i->second);
    nodes.erase(i->second); handles.erase(i);
}
#define KV(n, body) FN(n) { KeyValues *k = PM_HostKeyValues(SELF); (void)k; body }
FN("??2KeyValues@@SAPAXI@Z") { c->eax = slot(); return 0; }
FN("??0KeyValues@@QAE@PBD@Z") { KeyValues *k = new KeyValues(S(A(0))); nodes[SELF] = Node{k, 0}; handles[k] = SELF; RETSELF(1); }
KV("?deleteThis@KeyValues@@QAEXXZ", { if (k) { PM_ForgetKeyValues(k); k->deleteThis(); } return 0; })
KV("?AddSubKey@KeyValues@@QAEXPAV1@@Z", { k->AddSubKey(PM_HostKeyValues(A(0))); return 1; })
KV("?RemoveSubKey@KeyValues@@QAEXPAV1@@Z", { k->RemoveSubKey(PM_HostKeyValues(A(0))); return 1; })
KV("?FindKey@KeyValues@@QAEPAV1@PBD_N@Z", { c->eax = PM_KeyValues(k->FindKey(SN(A(0)), BOOLARG(1))); return 2; })
KV("?GetFirstSubKey@KeyValues@@QAEPAV1@XZ", { c->eax = PM_KeyValues(k->GetFirstSubKey()); return 0; })
KV("?GetNextKey@KeyValues@@QAEPAV1@XZ", { c->eax = PM_KeyValues(k->GetNextKey()); return 0; })
KV("?GetName@KeyValues@@QBEPBDXZ", { Node &n = nodes[SELF]; c->eax = n.name = PM_String(n.name, k->GetName()); return 0; })
KV("?SetName@KeyValues@@QAEXPBD@Z", { k->SetName(S(A(0))); return 1; })
KV("?GetFloat@KeyValues@@QAEMPBDM@Z", { RETURN_FLOAT(k->GetFloat(SN(A(0)), FARG(1))); return 2; })
KV("?GetInt@KeyValues@@QAEHPBDH@Z", { c->eax = k->GetInt(SN(A(0)), A(1)); return 2; })
KV("?GetUint64@KeyValues@@QAE_KPBD_K@Z", { uint64_t d; memcpy(&d, c->args + 1, 8); RETURN_64(k->GetUint64(SN(A(0)), d)); return 3; })
KV("?GetString@KeyValues@@QAEPBDPBD0@Z", {
    KeyValues *s = k->FindKey(SN(A(0)));
    c->eax = A(1);
    if (s && s->GetString((const char *)0, 0)) { uint32_t h = PM_KeyValues(s); G32(h + 4) = PM_String(G32(h + 4), s->GetString()); c->eax = G32(h + 4); }
    return 2;
})
KV("?GetColor@KeyValues@@QAE?AVColor@@PBDABV2@@Z", { Color r = k->GetColor(SN(A(1)), *(Color *)G(A(2))); memcpy(G(A(0)), &r, 4); c->eax = A(0); return 3; })
#define RESYNC if (KeyValues *s = k->FindKey(SN(A(0)))) { if (handles.count(s)) sync(handles[s], s); }
KV("?SetFloat@KeyValues@@QAEXPBDM@Z", { k->SetFloat(SN(A(0)), FARG(1)); return 2; })
KV("?SetInt@KeyValues@@QAEXPBDH@Z", { k->SetInt(SN(A(0)), A(1)); return 2; })
KV("?SetString@KeyValues@@QAEXPBD0@Z", { k->SetString(SN(A(0)), SN(A(1))); RESYNC return 2; })
KV("?SetUint64@KeyValues@@QAEXPBD_K@Z", { uint64_t v; memcpy(&v, c->args + 1, 8); k->SetUint64(SN(A(0)), v); return 3; })
KV("?UsesEscapeSequences@KeyValues@@QAEX_N@Z", { k->UsesEscapeSequences(BOOLARG(0)); return 1; })
KV("?LoadFromFile@KeyValues@@QAE_NPAVIBaseFileSystem@@PBD1P6A_N1@Z@Z", { c->eax = k->LoadFromFile(g_pFullFileSystem, S(A(1)), SN(A(2))); return 4; })
KV("?SaveToFile@KeyValues@@QAE_NPAVIBaseFileSystem@@PBD1@Z", { c->eax = k->SaveToFile(g_pFullFileSystem, S(A(1)), SN(A(2))); return 3; })
KV("?LoadFromBuffer@KeyValues@@QAE_NPBDAAVCUtlBuffer@@PAVIBaseFileSystem@@0P6A_N0@Z@Z", {
    GBuf *b = BUF(A(1)); CUtlBuffer h(0, 0, CUtlBuffer::TEXT_BUFFER);
    h.Put(G(b->p + b->get - b->off), b->maxput - b->get);
    c->eax = k->LoadFromBuffer(S(A(0)), h, g_pFullFileSystem, SN(A(3))); b->get = b->maxput; return 5;
})

/* slots as Microsoft's compiler numbers them, with overloads in reverse */
#define BFS(slot) FN("IBaseFileSystem#" #slot)
BFS(0) { c->eax = g_pFullFileSystem->Read(G(A(0)), A(1), (FileHandle_t)(intptr_t)A(2)); return 3; }
BFS(10) { c->eax = g_pFullFileSystem->FileExists(S(A(0)), SN(A(1))); return 2; }
BFS(13) { c->eax = g_pFullFileSystem->GetFileTime(S(A(0)), SN(A(1))); return 2; }
BFS(14) {
    CUtlBuffer h(0, 0, 0);
    c->eax = g_pFullFileSystem->ReadFile(S(A(0)), SN(A(1)), h, A(3), A(4));
    if (c->eax) bput(A(2), h.Base(), h.TellMaxPut());
    return 6;
}
BFS(15) {
    GBuf *b = BUF(A(2)); CUtlBuffer h(0, 0, b->flags);
    h.Put(G(b->p), b->maxput);
    c->eax = g_pFullFileSystem->WriteFile(S(A(0)), SN(A(1)), h);
    return 3;
}
