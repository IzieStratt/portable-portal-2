// Test-only: VGUI driving through the engine's own interfaces.
//
// Part of the harness, never of the game. Resolves IPanel/IVGui/IInputInternal
// (vgui2.dylib), ISurface (vguimatsurface.dylib) and IGameUI (client.dylib)
// with CreateInterface from the already loaded modules, then finds panels by
// name/class/path, reads their text and posts clicks and commands. Compiled as
// plain C++ so Valve's headers do not collide with AppKit's BOOL.
#include "uishim_vgui.h"

#include <ctype.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <string>
#include <vector>

#include <keyvalues.h>
#include <interfaces/interfaces.h>
#include <vgui/IInput.h>
#include <vgui/IVGui.h>
#include <vgui/ISurface.h>
#include <vgui/IPanel.h>
#include <vgui/iinputinternal.h>
#include <vgui/mousecode.h>
#include <gameui/igameui.h>
#include <ienginevgui.h>
#include <cdll_int.h>
#include <mathlib/vector.h>

// --------------------------------------------------------------------- modules

namespace {

struct Interfaces {
    vgui::IPanel *panel = nullptr;
    vgui::IVGui *vgui = nullptr;
    vgui::ISurface *surface = nullptr;
    vgui::IInputInternal *input = nullptr;
    IGameUI *gameui = nullptr;
    IEngineVGui *enginevgui = nullptr;
    IVEngineClient *engineclient = nullptr;
    std::string error;
};

Interfaces g_iface;

void *loaded_image(const char *basename) {
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const char *name = _dyld_get_image_name(i);
        if (!name) continue;
        const char *slash = strrchr(name, '/');
        const char *leaf = slash ? slash + 1 : name;
        if (strcmp(leaf, basename) == 0) return dlopen(name, RTLD_NOW);
    }
    return nullptr;
}

CreateInterfaceFn factory_for(const char *module) {
    void *handle = loaded_image(module);
    if (!handle) return nullptr;
    return (CreateInterfaceFn)dlsym(handle, "CreateInterface");
}

bool resolve_interfaces() {
    if (g_iface.panel) return true;
    CreateInterfaceFn vgui2 = factory_for("vgui2.dylib");
    CreateInterfaceFn matsurface = factory_for("vguimatsurface.dylib");
    CreateInterfaceFn client = factory_for("client.dylib");
    CreateInterfaceFn engine = factory_for("engine.dylib");
    if (!vgui2) { g_iface.error = "vgui2.dylib is not loaded"; return false; }
    g_iface.panel = (vgui::IPanel *)vgui2(VGUI_PANEL_INTERFACE_VERSION, nullptr);
    g_iface.vgui = (vgui::IVGui *)vgui2(VGUI_IVGUI_INTERFACE_VERSION, nullptr);
    g_iface.input = (vgui::IInputInternal *)vgui2(VGUI_INPUTINTERNAL_INTERFACE_VERSION, nullptr);
    if (matsurface) {
        g_iface.surface = (vgui::ISurface *)matsurface(VGUI_SURFACE_INTERFACE_VERSION, nullptr);
    }
    if (client) {
        g_iface.gameui = (IGameUI *)client(GAMEUI_INTERFACE_VERSION, nullptr);
    }
    if (engine) {
        g_iface.enginevgui = (IEngineVGui *)engine(VENGINE_VGUI_VERSION, nullptr);
        g_iface.engineclient = (IVEngineClient *)engine(VENGINE_CLIENT_INTERFACE_VERSION, nullptr);
    }
    if (!g_iface.panel || !g_iface.vgui || !g_iface.input) {
        g_iface.error = "CreateInterface failed for IPanel/IVGui/IInputInternal";
        return false;
    }
    if (!g_iface.surface) {
        g_iface.error = "CreateInterface failed for ISurface (vguimatsurface.dylib)";
        return false;
    }
    return true;
}

// ------------------------------------------------------------------------ json

void json_escape(std::string &out, const char *text) {
    if (!text) return;
    for (const unsigned char *p = (const unsigned char *)text; *p; p++) {
        switch (*p) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default:
            if (*p < 0x20) {
                char buffer[8];
                snprintf(buffer, sizeof(buffer), "\\u%04x", *p);
                out += buffer;
            } else {
                out += (char)*p;
            }
        }
    }
}

std::string wide_to_utf8(const wchar_t *text) {
    std::string out;
    if (!text) return out;
    for (const wchar_t *p = text; *p; p++) {
        unsigned int code = (unsigned int)*p;
        if (code > 0x10FFFF || (code >= 0xD800 && code <= 0xDFFF)) code = '?';
        if (code < 0x80) {
            out += (char)code;
        } else if (code < 0x800) {
            out += (char)(0xC0 | (code >> 6));
            out += (char)(0x80 | (code & 0x3F));
        } else if (code < 0x10000) {
            out += (char)(0xE0 | (code >> 12));
            out += (char)(0x80 | ((code >> 6) & 0x3F));
            out += (char)(0x80 | (code & 0x3F));
        } else {
            out += (char)(0xF0 | (code >> 18));
            out += (char)(0x80 | ((code >> 12) & 0x3F));
            out += (char)(0x80 | ((code >> 6) & 0x3F));
            out += (char)(0x80 | (code & 0x3F));
        }
    }
    return out;
}

// ---------------------------------------------------------------------- panels

const char *panel_name(vgui::VPANEL panel) {
    const char *name = g_iface.panel->GetName(panel);
    return name ? name : "";
}

const char *panel_class(vgui::VPANEL panel) {
    const char *name = g_iface.panel->GetClassName(panel);
    return name ? name : "";
}

void panel_roots(std::vector<vgui::VPANEL> &roots) {
    // Popups first (topmost last), then the embedded root, mirroring the
    // engine's own VGui_FindNamedPanels order.
    int count = g_iface.surface->GetPopupCount();
    for (int i = count - 1; i >= 0; i--) {
        vgui::VPANEL popup = g_iface.surface->GetPopup(i);
        if (popup) roots.push_back(popup);
    }
    vgui::VPANEL embedded = g_iface.surface->GetEmbeddedPanel();
    if (embedded) roots.push_back(embedded);
}

struct Match {
    vgui::VPANEL panel;
    std::string path;
};

void walk(vgui::VPANEL panel, const std::string &path, int depth,
          std::vector<Match> &out, std::vector<vgui::VPANEL> &all) {
    all.push_back(panel);
    out.push_back({panel, path});
    if (depth >= 64) return;
    int children = g_iface.panel->GetChildCount(panel);
    for (int i = 0; i < children; i++) {
        vgui::VPANEL child = g_iface.panel->GetChild(panel, i);
        if (!child) continue;
        walk(child, path + "/" + panel_name(child), depth + 1, out, all);
    }
}

std::vector<Match> all_panels() {
    std::vector<Match> matches;
    std::vector<vgui::VPANEL> all;
    std::vector<vgui::VPANEL> roots;
    panel_roots(roots);
    for (vgui::VPANEL root : roots) {
        std::string path = std::string("root:") + panel_class(root) + ":" + panel_name(root);
        walk(root, path, 0, matches, all);
    }
    // A popup is also reachable from the embedded root; keep the first path.
    std::vector<Match> unique;
    std::vector<vgui::VPANEL> seen;
    for (const Match &match : matches) {
        bool duplicate = false;
        for (vgui::VPANEL panel : seen) {
            if (panel == match.panel) { duplicate = true; break; }
        }
        if (!duplicate) {
            seen.push_back(match.panel);
            unique.push_back(match);
        }
    }
    return unique;
}

bool iequals(const std::string &a, const char *b) {
    size_t n = strlen(b);
    if (a.size() != n) return false;
    for (size_t i = 0; i < n; i++) {
        if (tolower((unsigned char)a[i]) != tolower((unsigned char)b[i])) return false;
    }
    return true;
}

bool istarts(const std::string &a, const char *b) {
    size_t n = strlen(b);
    if (a.size() < n) return false;
    for (size_t i = 0; i < n; i++) {
        if (tolower((unsigned char)a[i]) != tolower((unsigned char)b[i])) return false;
    }
    return true;
}

std::vector<Match> select(const std::string &selector) {
    std::vector<Match> panels = all_panels();
    std::string key = "name";
    std::string value = selector;
    size_t eq = selector.find('=');
    if (eq != std::string::npos) {
        key = selector.substr(0, eq);
        value = selector.substr(eq + 1);
    }
    std::vector<Match> exact, prefix, path_matches;
    for (const Match &match : panels) {
        if (key == "id") {
            char buffer[32];
            snprintf(buffer, sizeof(buffer), "%lu", (unsigned long)match.panel);
            if (value == buffer) exact.push_back(match);
        } else if (key == "class") {
            if (iequals(value, panel_class(match.panel))) exact.push_back(match);
        } else if (key == "path") {
            std::string path = match.path;
            if (!value.empty() && value[0] != '/') path = path.substr(path.find(':') + 1);
            if (path == value) path_matches.push_back(match);
        } else {
            if (iequals(value, panel_name(match.panel))) exact.push_back(match);
            else if (istarts(value, panel_name(match.panel)) && *panel_name(match.panel))
                prefix.push_back(match);
        }
    }
    if (!path_matches.empty()) return path_matches;
    if (!exact.empty()) return exact;
    return prefix;
}

std::string panel_text(vgui::VPANEL panel) {
    KeyValues *kv = new KeyValues("GetText");
    std::string text;
    if (g_iface.panel->RequestInfo(panel, kv)) {
        text = wide_to_utf8(kv->GetWString("text", L""));
    }
    kv->deleteThis();
    return text;
}

/* A Button's caption lives on a child Label, and RequestInfo chains to the
   parent, never to children, so look one level down for the usual controls. */
std::string panel_text_deep(vgui::VPANEL panel) {
    std::string text = panel_text(panel);
    if (!text.empty()) return text;
    int children = g_iface.panel->GetChildCount(panel);
    for (int i = 0; i < children; i++) {
        vgui::VPANEL child = g_iface.panel->GetChild(panel, i);
        if (!child) continue;
        const char *cls = panel_class(child);
        if (!cls || (strcmp(cls, "Label") != 0 && strcmp(cls, "CExLabel") != 0 &&
                     strcmp(cls, "URLLabel") != 0))
            continue;
        std::string child_text = panel_text(child);
        if (!child_text.empty()) return child_text;
    }
    return "";
}

std::string panel_field(vgui::VPANEL panel, const char *request, const char *key) {
    KeyValues *kv = new KeyValues(request);
    std::string value;
    if (g_iface.panel->RequestInfo(panel, kv)) value = kv->GetString(key, "");
    kv->deleteThis();
    return value;
}

void append_panel_json(std::string &out, const Match &match, int depth, int maxdepth) {
    vgui::VPANEL panel = match.panel;
    out += "{\"id\":";
    char buffer[32];
    snprintf(buffer, sizeof(buffer), "%lu", (unsigned long)panel);
    out += buffer;
    out += ",\"name\":\"";
    json_escape(out, panel_name(panel));
    out += "\",\"class\":\"";
    json_escape(out, panel_class(panel));
    out += "\",\"visible\":";
    out += g_iface.panel->IsVisible(panel) ? "true" : "false";
    out += ",\"enabled\":";
    out += g_iface.panel->IsEnabled(panel) ? "true" : "false";
    out += ",\"path\":\"";
    json_escape(out, match.path.c_str());
    out += "\"";
    std::string text = panel_text_deep(panel);
    if (!text.empty()) {
        out += ",\"text\":\"";
        json_escape(out, text.c_str());
        out += "\"";
    }
    if (depth < maxdepth) {
        int children = g_iface.panel->GetChildCount(panel);
        if (children > 0) {
            out += ",\"children\":[";
            std::vector<vgui::VPANEL> all;
            std::vector<Match> kids;
            for (int i = 0; i < children; i++) {
                vgui::VPANEL child = g_iface.panel->GetChild(panel, i);
                if (!child) continue;
                kids.push_back({child, match.path + "/" + panel_name(child)});
            }
            for (size_t i = 0; i < kids.size(); i++) {
                if (i) out += ",";
                append_panel_json(out, kids[i], depth + 1, maxdepth);
            }
            out += "]";
        }
    }
    out += "}";
}

// --------------------------------------------------------------------- actions

bool click_panel(vgui::VPANEL panel, bool with_mouse) {
    if (with_mouse) {
        int x = 0, y = 0, wide = 0, tall = 0;
        g_iface.panel->GetAbsPos(panel, x, y);
        g_iface.panel->GetSize(panel, wide, tall);
        if (wide <= 0 || tall <= 0) return false;
        g_iface.input->InternalCursorMoved(x + wide / 2, y + tall / 2);
    }
    KeyValues *pressed = new KeyValues("MousePressed", "code", (int)MOUSE_LEFT);
    g_iface.panel->SendMessage(panel, pressed, 0);
    pressed->deleteThis();
    KeyValues *released = new KeyValues("MouseReleased", "code", (int)MOUSE_LEFT);
    g_iface.panel->SendMessage(panel, released, 0);
    released->deleteThis();
    return true;
}

std::string selector_json(const std::vector<Match> &matches) {
    std::string out = "[";
    for (size_t i = 0; i < matches.size(); i++) {
        if (i) out += ",";
        out += "{\"id\":";
        char buffer[32];
        snprintf(buffer, sizeof(buffer), "%lu", (unsigned long)matches[i].panel);
        out += buffer;
        out += ",\"name\":\"";
        json_escape(out, panel_name(matches[i].panel));
        out += "\",\"class\":\"";
        json_escape(out, panel_class(matches[i].panel));
        out += "\",\"path\":\"";
        json_escape(out, matches[i].path.c_str());
        out += "\",\"visible\":";
        out += g_iface.panel->IsVisible(matches[i].panel) ? "true" : "false";
        out += "}";
    }
    out += "]";
    return out;
}

std::string error_json(const std::string &message) {
    std::string out = "{\"ok\":false,\"error\":\"";
    json_escape(out, message.c_str());
    out += "\"}";
    return out;
}

std::vector<std::string> split_tabs(const std::string &line) {
    std::vector<std::string> fields;
    size_t start = 0;
    while (true) {
        size_t tab = line.find('\t', start);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(start));
            break;
        }
        fields.push_back(line.substr(start, tab - start));
        start = tab + 1;
    }
    return fields;
}

std::string handle(const std::string &line) {
    std::vector<std::string> fields = split_tabs(line);
    if (fields.empty() || fields[0].empty()) return error_json("empty request");
    const std::string &verb = fields[0];
    if (verb == "ping") {
        if (!resolve_interfaces()) return error_json(g_iface.error);
        return "{\"ok\":true,\"pong\":true}";
    }
    if (!resolve_interfaces()) return error_json(g_iface.error);

    if (verb == "tree") {
        int maxdepth = fields.size() > 1 ? atoi(fields[1].c_str()) : 6;
        std::vector<vgui::VPANEL> roots;
        panel_roots(roots);
        std::string out = "{\"ok\":true,\"roots\":[";
        for (size_t i = 0; i < roots.size(); i++) {
            if (i) out += ",";
            std::string path = std::string("root:") + panel_class(roots[i]) + ":" +
                               panel_name(roots[i]);
            append_panel_json(out, {roots[i], path}, 0, maxdepth);
        }
        out += "]}";
        return out;
    }
    if (verb == "find") {
        std::vector<Match> matches = select(fields.size() > 1 ? fields[1] : "");
        return "{\"ok\":true,\"matches\":" + selector_json(matches) + "}";
    }
    if (verb == "text") {
        std::vector<Match> matches = select(fields.size() > 1 ? fields[1] : "");
        std::string out = "{\"ok\":true,\"panels\":[";
        for (size_t i = 0; i < matches.size(); i++) {
            if (i) out += ",";
            out += "{\"name\":\"";
            json_escape(out, panel_name(matches[i].panel));
            out += "\",\"class\":\"";
            json_escape(out, panel_class(matches[i].panel));
            out += "\",\"text\":\"";
            json_escape(out, panel_text_deep(matches[i].panel).c_str());
            out += "\"}";
        }
        out += "]}";
        return out;
    }
    if (verb == "info") {
        std::vector<Match> matches = select(fields.size() > 1 ? fields[1] : "");
        std::string out = "{\"ok\":true,\"panels\":[";
        for (size_t i = 0; i < matches.size(); i++) {
            if (i) out += ",";
            vgui::VPANEL panel = matches[i].panel;
            out += "{\"id\":";
            char buffer[32];
            snprintf(buffer, sizeof(buffer), "%lu", (unsigned long)panel);
            out += buffer;
            out += ",\"name\":\"";
            json_escape(out, panel_name(panel));
            out += "\",\"class\":\"";
            json_escape(out, panel_class(panel));
            out += "\",\"visible\":";
            out += g_iface.panel->IsVisible(panel) ? "true" : "false";
            out += ",\"enabled\":";
            out += g_iface.panel->IsEnabled(panel) ? "true" : "false";
            out += ",\"text\":\"";
            json_escape(out, panel_text_deep(panel).c_str());
            out += "\",\"command\":\"";
            json_escape(out, panel_field(panel, "GetCommand", "command").c_str());
            out += "\"}";
        }
        out += "]}";
        return out;
    }
    if (verb == "click" || verb == "clickmouse") {
        std::vector<Match> matches = select(fields.size() > 1 ? fields[1] : "");
        if (matches.empty()) return error_json("no panel matches " + (fields.size() > 1 ? fields[1] : ""));
        bool with_mouse = verb == "clickmouse";
        int clicked = 0;
        for (const Match &match : matches) {
            if (click_panel(match.panel, with_mouse)) clicked++;
        }
        std::string out = "{\"ok\":true,\"clicked\":" + std::to_string(clicked) +
                          ",\"panels\":" + selector_json(matches) + "}";
        return out;
    }
    if (verb == "command") {
        if (fields.size() < 3) return error_json("usage: command <selector> <command>");
        std::vector<Match> matches = select(fields[1]);
        if (matches.empty()) return error_json("no panel matches " + fields[1]);
        for (const Match &match : matches) {
            KeyValues *kv = new KeyValues("Command", "command", fields[2].c_str());
            g_iface.panel->SendMessage(match.panel, kv, 0);
            kv->deleteThis();
        }
        return "{\"ok\":true,\"sent\":" + std::to_string(matches.size()) + "}";
    }
    if (verb == "gameui") {
        std::string action = fields.size() > 1 ? fields[1] : "";
        if (!g_iface.enginevgui) return error_json("engine.dylib IEngineVGui is unavailable");
        if (action == "activate") {
            /* The same call the engine's gameui_activate command makes: show
               the GameUI panels and tell the client its UI was activated. */
            g_iface.enginevgui->ActivateGameUI();
        } else if (action == "hide") {
            vgui::VPANEL panel = g_iface.enginevgui->GetPanel(PANEL_GAMEUIDLL);
            if (!panel) return error_json("PANEL_GAMEUIDLL is not available");
            g_iface.panel->SetVisible(panel, false);
        } else if (action == "visible") {
            return std::string("{\"ok\":true,\"visible\":") +
                   (g_iface.enginevgui->IsGameUIVisible() ? "true" : "false") + "}";
        } else {
            return error_json("usage: gameui <activate|hide|visible>");
        }
        return "{\"ok\":true}";
    }
    if (verb == "key") {
        if (fields.size() < 3) return error_json("usage: key <pressed|released|typed> <code>");
        int code = atoi(fields[2].c_str());
        if (fields[1] == "pressed") g_iface.input->InternalKeyCodePressed((vgui::KeyCode)code);
        else if (fields[1] == "released") g_iface.input->InternalKeyCodeReleased((vgui::KeyCode)code);
        else if (fields[1] == "typed") g_iface.input->InternalKeyCodeTyped((vgui::KeyCode)code);
        else return error_json("usage: key <pressed|released|typed> <code>");
        return "{\"ok\":true}";
    }
    if (verb == "focus") {
        vgui::VPANEL focus = g_iface.input->GetFocus();
        std::string out = "{\"ok\":true,\"focus\":{\"name\":\"";
        json_escape(out, focus ? panel_name(focus) : "");
        out += "\",\"class\":\"";
        json_escape(out, focus ? panel_class(focus) : "");
        out += "\"}}";
        return out;
    }

    if (verb == "viewangles") {
        if (!g_iface.engineclient) return error_json("engine.dylib IVEngineClient is unavailable");
        if (fields.size() < 3) return error_json("usage: viewangles <pitch> <yaw> [roll]");
        QAngle angles(atof(fields[1].c_str()), atof(fields[2].c_str()),
                      fields.size() > 3 ? atof(fields[3].c_str()) : 0.0f);
        g_iface.engineclient->SetViewAngles(angles);
        return "{\"ok\":true}";
    }
    if (verb == "angles") {
        if (!g_iface.engineclient) return error_json("engine.dylib IVEngineClient is unavailable");
        QAngle angles;
        g_iface.engineclient->GetViewAngles(angles);
        char buffer[160];
        snprintf(buffer, sizeof(buffer), "{\"ok\":true,\"pitch\":%.3f,\"yaw\":%.3f,\"roll\":%.3f}",
                 angles.x, angles.y, angles.z);
        return buffer;
    }
    if (verb == "clientcmd") {
        /* The same path CGameUI uses to run a client command; unlike the
           netconsole it also works while a demo plays back. */
        if (!g_iface.engineclient) return error_json("engine.dylib IVEngineClient is unavailable");
        if (fields.size() < 2) return error_json("usage: clientcmd <command>");
        g_iface.engineclient->ExecuteClientCmd(fields[1].c_str());
        return "{\"ok\":true}";
    }
    return error_json("unknown verb " + verb);
}


}  // namespace

std::string uishim_handle(const std::string &line) {
    return handle(line);
}
