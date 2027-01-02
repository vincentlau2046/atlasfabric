/* af-tray-helper.c — AtlasFabric 桌面托盘伴侣（linux，块12 O6 S3b）
 *
 * 供应链形态（R-O6-1/N-O6-4 评审裁定）：本源码入仓可审计；二进制由
 * vince-pc 编译（gcc + libglib2.0-dev）后连同 sha256 + build-info
 * manifest（gcc 版本+完整编译命令+本文件 sha256）独立 PR 入库；运行时
 * 树位置 atlasfabric_gateway/_native/af-tray-helper（build 审计白名单
 * 双树双锁之 linux 侧：运行时树唯一 ELF）。
 *
 * 线格式（tray_protocol.py 单一事实源，v1）：
 * - stdin（UTF-8、换行分帧）：{"v":1,"type":"state","state":"running|
 *   degraded|stopped","owned":bool,"menu":[{"id":…,"label":…,"action":…}]}
 * - stdout：{"v":1,"type":"event","action":…}（动作闭合集见 Python 面）
 * - stdin EOF = 退出（Python 侧生命周期耦合：管道关闭即随行）。
 *
 * 桌面面（接口 XML 自本机 libappindicator3/libdbusmenu-glib 运行时
 * 内嵌 introspection 提取——签名级实证，非记忆稿）：
 * - 自持 bus 名 org.atlasfabric.Tray；导出 /StatusNotifierItem
 *   （org.kde.StatusNotifierItem）+ /MenuBar（com.canonical.dbusmenu）；
 *   向 org.kde.StatusNotifierWatcher.RegisterStatusNotifierItem 注册。
 * - 菜单激活（Event(id,"clicked")）→ stdout 事件行；布局变更 →
 *   LayoutUpdated 信号；图标变更 → IconName 属性 + NewIcon 信号。
 * - 图标 v1 用主题标准件（emblem-default/dialog-warning/dialog-error）；
 *   产品主题图标包为打包位后续项（Python gdbus 骨架面用 atlasfabric-
 *   tray-* 名，两词汇表各自独立渲染，互不依赖）。
 * - 菜单文案/控制权分型归 Python 侧（本助手哑渲染——R-O6-3/R-O6-4：
 *   不控制非自有网关、菜单永不展示密钥，均由 Python 菜单模型保证）。
 *
 * 依赖：libgio-2.0（glib2=既定桌面标准件，零新运行时依赖）。
 * 编译：gcc -O2 -Wall -Wextra -o af-tray-helper af-tray-helper.c \
 *       $(pkg-config --cflags --libs gio-2.0)
 */

#include <gio/gio.h>
#include <glib.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

/* ---------------- 最小 JSON 解析（线格式受信面：写者=自家 Python 循环；
 * 解析面仍按病态输入钉死——越界/畸形行整行丢弃） ---------------- */

typedef enum { J_NULL, J_BOOL, J_NUM, J_STR, J_ARR, J_OBJ } JType;

typedef struct JVal JVal;
struct JVal {
    JType type;
    gboolean b;
    double num;
    char *str;              /* J_STR */
    GPtrArray *arr;         /* J_ARR: JVal* */
    GPtrArray *keys;        /* J_OBJ: char* */
    GPtrArray *vals;        /* J_OBJ: JVal* */
};

static void jfree_val(JVal *v);

static JVal *jnew(JType t) {
    JVal *v = g_new0(JVal, 1);
    v->type = t;
    if (t == J_ARR || t == J_OBJ) {
        v->arr = g_ptr_array_new_with_free_func(NULL);
        v->keys = g_ptr_array_new_with_free_func(g_free);
        v->vals = g_ptr_array_new_with_free_func((GDestroyNotify)jfree_val);
    }
    return v;
}

static void jfree_val(JVal *v) {
    if (!v) return;
    g_free(v->str);
    if (v->arr) { g_ptr_array_foreach(v->arr, (GFunc)jfree_val, NULL); g_ptr_array_unref(v->arr); }
    if (v->keys) g_ptr_array_unref(v->keys);
    if (v->vals) g_ptr_array_unref(v->vals);
    g_free(v);
}

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    return p;
}

static char *parse_string(const char **pp) {
    const char *p = *pp;
    if (*p != '"') return NULL;
    p++;
    GString *gs = g_string_new(NULL);
    while (*p && *p != '"') {
        if (*p == '\\' && p[1]) {
            p++;
            switch (*p) {
            case 'n': g_string_append_c(gs, '\n'); break;
            case 't': g_string_append_c(gs, '\t'); break;
            case 'r': g_string_append_c(gs, '\r'); break;
            case 'b': case 'f': break;
            case 'u': { /* \uXXXX：完整 BMP UTF-8 解码 */
                if (g_ascii_isxdigit(p[1]) && g_ascii_isxdigit(p[2]) &&
                    g_ascii_isxdigit(p[3]) && g_ascii_isxdigit(p[4])) {
                    gunichar cp = (gunichar)(
                             (g_ascii_xdigit_value(p[1]) << 12) |
                             (g_ascii_xdigit_value(p[2]) << 8) |
                             (g_ascii_xdigit_value(p[3]) << 4) |
                              g_ascii_xdigit_value(p[4]));
                    if (cp > 0 && g_unichar_validate(cp))
                        g_string_append_unichar(gs, cp);
                    p += 4;
                } else { g_string_free(gs, TRUE); return NULL; }
                break;
            }
            default: g_string_append_c(gs, *p); break;
            }
            p++;
        } else {
            g_string_append_c(gs, *p++);
        }
    }
    if (*p != '"') { g_string_free(gs, TRUE); return NULL; }
    *pp = p + 1;
    return g_string_free(gs, FALSE);
}

static JVal *parse_value(const char **pp, int depth);

static JVal *parse_object(const char **pp, int depth) {
    const char *p = *pp;
    if (*p != '{') return NULL;
    p = skip_ws(p + 1);
    JVal *obj = jnew(J_OBJ);
    if (*p == '}') { *pp = p + 1; return obj; }
    while (*p) {
        p = skip_ws(p);
        char *key = parse_string(&p);
        if (!key) { jfree_val(obj); return NULL; }
        p = skip_ws(p);
        if (*p != ':') { g_free(key); jfree_val(obj); return NULL; }
        p = skip_ws(p + 1);
        JVal *val = parse_value(&p, depth + 1);
        if (!val) { g_free(key); jfree_val(obj); return NULL; }
        g_ptr_array_add(obj->keys, key);
        g_ptr_array_add(obj->vals, val);
        p = skip_ws(p);
        if (*p == ',') { p++; continue; }
        if (*p == '}') { *pp = p + 1; return obj; }
        jfree_val(obj); return NULL;
    }
    jfree_val(obj); return NULL;
}

static JVal *parse_array(const char **pp, int depth) {
    const char *p = *pp;
    if (*p != '[') return NULL;
    p = skip_ws(p + 1);
    JVal *arr = jnew(J_ARR);
    if (*p == ']') { *pp = p + 1; return arr; }
    while (*p) {
        p = skip_ws(p);
        JVal *val = parse_value(&p, depth + 1);
        if (!val) { jfree_val(arr); return NULL; }
        g_ptr_array_add(arr->arr, val);
        p = skip_ws(p);
        if (*p == ',') { p++; continue; }
        if (*p == ']') { *pp = p + 1; return arr; }
        jfree_val(arr); return NULL;
    }
    jfree_val(arr); return NULL;
}

static JVal *parse_value(const char **pp, int depth) {
    if (depth > 16) return NULL;  /* 深度上界（协议卫生） */
    const char *p = skip_ws(*pp);
    if (*p == '{') return parse_object(pp, depth);
    if (*p == '[') return parse_array(pp, depth);
    if (*p == '"') {
        JVal *v = jnew(J_STR);
        v->str = parse_string(pp);
        if (!v->str) { jfree_val(v); return NULL; }
        return v;
    }
    if (!strncmp(p, "true", 4)) { *pp = p + 4; JVal *v = jnew(J_BOOL); v->b = TRUE; return v; }
    if (!strncmp(p, "false", 5)) { *pp = p + 5; JVal *v = jnew(J_BOOL); v->b = FALSE; return v; }
    if (!strncmp(p, "null", 4)) { *pp = p + 4; return jnew(J_NULL); }
    if (*p == '-' || (*p >= '0' && *p <= '9')) {
        char *end = NULL;
        double d = g_ascii_strtod(p, &end);
        if (end == p) return NULL;
        *pp = end;
        JVal *v = jnew(J_NUM); v->num = d; return v;
    }
    return NULL;
}

static JVal *json_parse(const char *line) {
    const char *p = line;
    JVal *v = parse_value(&p, 0);
    if (v && *skip_ws(p) != '\0') { jfree_val(v); return NULL; }  /* 行尾必须净 */
    return v;
}

static JVal *jobj_get(const JVal *obj, const char *key) {
    if (!obj || obj->type != J_OBJ) return NULL;
    for (guint i = 0; i < obj->keys->len; i++)
        if (!strcmp(g_ptr_array_index(obj->keys, i), key))
            return g_ptr_array_index(obj->vals, i);
    return NULL;
}

/* ---------------- 状态模型 ---------------- */

typedef struct {
    gint64 id;
    char *label;
    char *action;
} MenuItem;

static struct {
    char state[16];        /* running/degraded/stopped */
    MenuItem *items;
    guint n_items;
    guint revision;        /* dbusmenu 布局版本（>=1，每次菜单重建 +1） */
} tray = { "stopped", NULL, 0, 1 };

static GDBusConnection *bus = NULL;
static GMainLoop *loop = NULL;
static gboolean bus_name_owned = FALSE;

static const char *tooltip_for_state(const char *state) {
    if (!strcmp(state, "running"))  return "AtlasFabric · 运行正常";
    if (!strcmp(state, "degraded")) return "AtlasFabric · 部分降级";
    return "AtlasFabric · 未运行";
}

/* 22x22 ARGB32（网络字节序：A,R,G,B）状态圆标，深浅色顶栏均清晰可辨、零外部主题依赖 */
static GVariant *build_icon_pixmap(const char *state) {
    const gint32 W = 22, H = 22;
    guchar fill_r = 0xEF, fill_g = 0x44, fill_b = 0x44; /* stopped: red */
    if (!strcmp(state, "running")) {
        fill_r = 0x22; fill_g = 0xC5; fill_b = 0x5E;    /* running: green */
    } else if (!strcmp(state, "degraded")) {
        fill_r = 0xF5; fill_g = 0x9E; fill_b = 0x0B;    /* degraded: amber */
    }
    guchar pixels[22 * 22 * 4];
    memset(pixels, 0, sizeof(pixels));
    const double cx = 10.5, cy = 10.5;
    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            double dx = (double)x - cx;
            double dy = (double)y - cy;
            double d2 = dx * dx + dy * dy;
            guchar a = 0, r = 0, g = 0, b = 0;
            if (d2 <= 64.0) {           /* r <= 8.0: 实心状态色 */
                a = 0xFF; r = fill_r; g = fill_g; b = fill_b;
            } else if (d2 <= 90.25) {   /* 8.0 < r <= 9.5: 白色外环 */
                a = 0xF0; r = 0xFF; g = 0xFF; b = 0xFF;
            }
            /* 内嵌简洁菱形白点（Atlas 标识） */
            double md = (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
            if (md <= 3.2) {
                a = 0xFF; r = 0xFF; g = 0xFF; b = 0xFF;
            }
            int idx = (y * W + x) * 4;
            pixels[idx + 0] = a;
            pixels[idx + 1] = r;
            pixels[idx + 2] = g;
            pixels[idx + 3] = b;
        }
    }
    GVariant *bytes = g_variant_new_fixed_array(
        G_VARIANT_TYPE_BYTE, pixels, sizeof(pixels), 1);
    GVariantBuilder arr;
    g_variant_builder_init(&arr, G_VARIANT_TYPE("a(iiay)"));
    g_variant_builder_add(&arr, "(ii@ay)", W, H, bytes);
    return g_variant_builder_end(&arr);
}

/* ---------------- 事件输出（helper → Python stdout） ---------------- */

static void emit_event(const char *action) {
    /* 动作闭合集由 Python 侧 decode_event_line 把关；此处仅回传 */
    gchar *line = g_strdup_printf(
        "{\"v\":1,\"type\":\"event\",\"action\":\"%s\"}\n", action);
    fputs(line, stdout);
    fflush(stdout);  /* 行即时性：菜单动作不积压 */
    g_free(line);
}

/* ---------------- dbusmenu（/MenuBar, com.canonical.dbusmenu） ---------------- */

static const MenuItem *find_menu_item(gint64 id) {
    for (guint i = 0; i < tray.n_items; i++) {
        if (tray.items[i].id == id) return &tray.items[i];
    }
    return NULL;
}

static void fill_item_props(GVariantBuilder *props, gint64 id) {
    if (id == 0) {
        g_variant_builder_add(props, "{sv}", "children-display",
                              g_variant_new_string("submenu"));
        return;
    }
    const MenuItem *it = find_menu_item(id);
    if (!it) return;
    g_variant_builder_add(props, "{sv}", "type",
                          g_variant_new_string("standard"));
    g_variant_builder_add(props, "{sv}", "label",
                          g_variant_new_string(it->label));
    g_variant_builder_add(props, "{sv}", "enabled",
                          g_variant_new_boolean(TRUE));
    g_variant_builder_add(props, "{sv}", "visible",
                          g_variant_new_boolean(TRUE));
}

/* 节点构造（递归经 av 变体箱——签名自 libdbusmenu 运行时内嵌 XML 实证：
 * GetLayout → (u revision, (ia{sv}av) layout)） */
static GVariant *layout_node(gint64 id) {
    GVariantBuilder props, children;
    g_variant_builder_init(&props, G_VARIANT_TYPE("a{sv}"));
    fill_item_props(&props, id);
    g_variant_builder_init(&children, G_VARIANT_TYPE("av"));
    if (id == 0) {
        for (guint i = 0; i < tray.n_items; i++) {
            GVariant *node = layout_node(tray.items[i].id);
            g_variant_builder_add(&children, "v", node);
        }
    }
    return g_variant_new("(ia{sv}av)", (gint32)id, &props, &children);
}

static void emit_layout_updated(void) {
    if (!bus) return;
    g_dbus_connection_emit_signal(
        bus, NULL, "/MenuBar", "com.canonical.dbusmenu", "LayoutUpdated",
        g_variant_new("(ui)", tray.revision, (gint32)0), NULL);
}

static void handle_dbusmenu_method(GDBusConnection *conn, const gchar *sender,
                                   const gchar *object_path,
                                   const gchar *interface_name,
                                   const gchar *method_name,
                                   GVariant *parameters,
                                   GDBusMethodInvocation *invocation,
                                   gpointer user_data) {
    (void)conn; (void)sender; (void)object_path; (void)interface_name;
    (void)user_data;
    if (!strcmp(method_name, "GetLayout")) {
        /* parentId 取首参；recursionDepth/propertyNames 忽略（扁平菜单）。
         * 返回 (u revision, (ia{sv}av) layout)——与 menu_xml 签名逐字节一致。 */
        GVariant *pv = g_variant_get_child_value(parameters, 0);
        gint32 parent = g_variant_get_int32(pv);
        g_variant_unref(pv);
        GVariant *layout = layout_node(parent);
        g_dbus_method_invocation_return_value(
            invocation, g_variant_new("(u@(ia{sv}av))", tray.revision, layout));
    } else if (!strcmp(method_name, "GetGroupProperties")) {
        GVariantBuilder rows;
        g_variant_builder_init(&rows, G_VARIANT_TYPE("a(ia{sv})"));
        GVariant *ids_var = g_variant_get_child_value(parameters, 0);
        GVariantIter ids;
        GVariant *idv;
        g_variant_iter_init(&ids, ids_var);
        while ((idv = g_variant_iter_next_value(&ids))) {
            gint64 id = g_variant_get_int32(idv);
            if (id == 0 || find_menu_item(id) != NULL) {
                GVariantBuilder pb;
                g_variant_builder_init(&pb, G_VARIANT_TYPE("a{sv}"));
                fill_item_props(&pb, id);
                g_variant_builder_add(&rows, "(ia{sv})", (gint32)id, &pb);
            }
            g_variant_unref(idv);
        }
        g_variant_unref(ids_var);
        g_dbus_method_invocation_return_value(
            invocation, g_variant_new("(a(ia{sv}))", &rows));
    } else if (!strcmp(method_name, "GetProperty")) {
        gint32 id;
        const gchar *name;
        g_variant_get(parameters, "(i&s)", &id, &name);
        GVariant *val = NULL;
        if (id == 0 && !strcmp(name, "children-display")) {
            val = g_variant_new_string("submenu");
        } else {
            const MenuItem *it = find_menu_item(id);
            if (it) {
                if (!strcmp(name, "label"))
                    val = g_variant_new_string(it->label);
                else if (!strcmp(name, "enabled") || !strcmp(name, "visible"))
                    val = g_variant_new_boolean(TRUE);
                else if (!strcmp(name, "type"))
                    val = g_variant_new_string("standard");
            }
        }
        if (!val) val = g_variant_new_string("");
        g_dbus_method_invocation_return_value(
            invocation, g_variant_new("(v)", val));
    } else if (!strcmp(method_name, "AboutToShow")) {
        g_dbus_method_invocation_return_value(
            invocation, g_variant_new("(b)", FALSE));
    } else if (!strcmp(method_name, "Event")) {
        gint32 id = 0;
        const gchar *event_id = NULL;
        GVariant *ev_data = NULL;
        guint32 timestamp = 0;
        g_variant_get(parameters, "(i&svu)", &id, &event_id, &ev_data, &timestamp);
        if (ev_data) g_variant_unref(ev_data);
        if (event_id && !strcmp(event_id, "clicked")) {
            const MenuItem *it = find_menu_item(id);
            if (it) emit_event(it->action);
        }
        g_dbus_method_invocation_return_value(invocation, NULL);
    } else if (!strcmp(method_name, "EventGroup")) {
        GVariant *ev_arr = g_variant_get_child_value(parameters, 0);
        GVariantIter iter;
        g_variant_iter_init(&iter, ev_arr);
        gint32 id = 0;
        const gchar *event_id = NULL;
        GVariant *ev_data = NULL;
        guint32 timestamp = 0;
        while (g_variant_iter_loop(&iter, "(i&svu)", &id, &event_id, &ev_data, &timestamp)) {
            if (event_id && !strcmp(event_id, "clicked")) {
                const MenuItem *it = find_menu_item(id);
                if (it) emit_event(it->action);
            }
        }
        g_variant_unref(ev_arr);
        GVariantBuilder errs;
        g_variant_builder_init(&errs, G_VARIANT_TYPE("ai"));
        g_dbus_method_invocation_return_value(
            invocation, g_variant_new("(ai)", &errs));
    } else {
        g_dbus_method_invocation_return_dbus_error(
            invocation, "org.freedesktop.DBus.Error.UnknownMethod",
            "dbusmenu: unknown method");
    }
}

static GVariant *menu_get_property(GDBusConnection *conn, const gchar *sender,
                                   const gchar *object_path,
                                   const gchar *interface_name,
                                   const gchar *property_name,
                                   GError **error, gpointer user_data) {
    (void)conn; (void)sender; (void)object_path; (void)interface_name;
    (void)error; (void)user_data;
    if (!strcmp(property_name, "Version"))       return g_variant_new_uint32(3);
    if (!strcmp(property_name, "TextDirection")) return g_variant_new_string("ltr");
    if (!strcmp(property_name, "Status"))        return g_variant_new_string("normal");
    if (!strcmp(property_name, "IconThemePath")) return g_variant_new_strv(NULL, 0);
    return NULL;
}

/* ---------------- SNI item（/StatusNotifierItem） ---------------- */

static void handle_item_method(GDBusConnection *conn, const gchar *sender,
                               const gchar *object_path,
                               const gchar *interface_name,
                               const gchar *method_name,
                               GVariant *parameters,
                               GDBusMethodInvocation *invocation,
                               gpointer user_data) {
    (void)conn; (void)sender; (void)object_path; (void)interface_name;
    (void)parameters; (void)user_data;
    if (!strcmp(method_name, "Activate")) {
        emit_event("open_webui");
    }
    g_dbus_method_invocation_return_value(invocation, NULL);
}

static GVariant *item_get_property(GDBusConnection *conn, const gchar *sender,
                                   const gchar *object_path,
                                   const gchar *interface_name,
                                   const gchar *property_name,
                                   GError **error, gpointer user_data) {
    (void)conn; (void)sender; (void)object_path; (void)interface_name;
    (void)error; (void)user_data;
    if (!strcmp(property_name, "Id"))                return g_variant_new_string("atlasfabric");
    if (!strcmp(property_name, "Category"))          return g_variant_new_string("ApplicationStatus");
    if (!strcmp(property_name, "Status"))            return g_variant_new_string("Active");
    if (!strcmp(property_name, "Title"))             return g_variant_new_string("AtlasFabric");
    if (!strcmp(property_name, "IconName"))          return g_variant_new_string("");
    if (!strcmp(property_name, "IconPixmap"))        return build_icon_pixmap(tray.state);
    if (!strcmp(property_name, "IconThemePath"))     return g_variant_new_string("");
    if (!strcmp(property_name, "AttentionIconName")) return g_variant_new_string("");
    if (!strcmp(property_name, "OverlayIconName"))   return g_variant_new_string("");
    if (!strcmp(property_name, "WindowId"))          return g_variant_new_uint32(0);
    if (!strcmp(property_name, "ItemIsMenu"))        return g_variant_new_boolean(TRUE);
    if (!strcmp(property_name, "Menu"))              return g_variant_new_object_path("/MenuBar");
    if (!strcmp(property_name, "ToolTip")) {
        GVariantBuilder empty_pix;
        g_variant_builder_init(&empty_pix, G_VARIANT_TYPE("a(iiay)"));
        return g_variant_new("(sa(iiay)ss)", "", &empty_pix, "AtlasFabric",
                             tooltip_for_state(tray.state));
    }
    return NULL;  /* 未知属性 → GDBus 以错误应答 */
}

/* ---------------- 接口 XML（签名自运行时库内嵌 introspection 实证） ---------------- */

static const gchar item_xml[] =
    "<node>"
    "  <interface name='org.kde.StatusNotifierItem'>"
    "    <property name='Id' type='s' access='read'/>"
    "    <property name='Category' type='s' access='read'/>"
    "    <property name='Status' type='s' access='read'/>"
    "    <property name='Title' type='s' access='read'/>"
    "    <property name='IconName' type='s' access='read'/>"
    "    <property name='IconPixmap' type='a(iiay)' access='read'/>"
    "    <property name='IconThemePath' type='s' access='read'/>"
    "    <property name='AttentionIconName' type='s' access='read'/>"
    "    <property name='OverlayIconName' type='s' access='read'/>"
    "    <property name='WindowId' type='u' access='read'/>"
    "    <property name='ItemIsMenu' type='b' access='read'/>"
    "    <property name='Menu' type='o' access='read'/>"
    "    <property name='ToolTip' type='(sa(iiay)ss)' access='read'/>"
    "    <method name='Activate'>"
    "      <arg type='i' name='x' direction='in'/>"
    "      <arg type='i' name='y' direction='in'/>"
    "    </method>"
    "    <method name='Scroll'>"
    "      <arg type='i' name='delta' direction='in'/>"
    "      <arg type='s' name='orientation' direction='in'/>"
    "    </method>"
    "    <method name='SecondaryActivate'>"
    "      <arg type='i' name='x' direction='in'/>"
    "      <arg type='i' name='y' direction='in'/>"
    "    </method>"
    "    <signal name='NewIcon'/>"
    "    <signal name='NewStatus'><arg type='s' name='status' direction='out'/></signal>"
    "    <signal name='NewTitle'/>"
    "    <signal name='NewToolTip'/>"
    "  </interface>"
    "</node>";

static const gchar menu_xml[] =
    "<node>"
    "  <interface name='com.canonical.dbusmenu'>"
    "    <property name='Version' type='u' access='read'/>"
    "    <property name='TextDirection' type='s' access='read'/>"
    "    <property name='Status' type='s' access='read'/>"
    "    <property name='IconThemePath' type='as' access='read'/>"
    "    <method name='GetLayout'>"
    "      <arg type='i' name='parentId' direction='in'/>"
    "      <arg type='i' name='recursionDepth' direction='in'/>"
    "      <arg type='as' name='propertyNames' direction='in'/>"
    "      <arg type='u' name='revision' direction='out'/>"
    "      <arg type='(ia{sv}av)' name='layout' direction='out'/>"
    "    </method>"
    "    <method name='GetGroupProperties'>"
    "      <arg type='ai' name='ids' direction='in'/>"
    "      <arg type='as' name='propertyNames' direction='in'/>"
    "      <arg type='a(ia{sv})' name='properties' direction='out'/>"
    "    </method>"
    "    <method name='GetProperty'>"
    "      <arg type='i' name='id' direction='in'/>"
    "      <arg type='s' name='name' direction='in'/>"
    "      <arg type='v' name='value' direction='out'/>"
    "    </method>"
    "    <method name='Event'>"
    "      <arg type='i' name='id' direction='in'/>"
    "      <arg type='s' name='eventId' direction='in'/>"
    "      <arg type='v' name='data' direction='in'/>"
    "      <arg type='u' name='timestamp' direction='in'/>"
    "    </method>"
    "    <method name='EventGroup'>"
    "      <arg type='a(isvu)' name='events' direction='in'/>"
    "      <arg type='ai' name='idErrors' direction='out'/>"
    "    </method>"
    "    <method name='AboutToShow'>"
    "      <arg type='i' name='id' direction='in'/>"
    "      <arg type='b' name='needUpdate' direction='out'/>"
    "    </method>"
    "    <signal name='ItemsPropertiesUpdated'>"
    "      <arg type='a(ia{sv})' name='updatedProps' direction='out'/>"
    "      <arg type='a(ias)' name='removedProps' direction='out'/>"
    "    </signal>"
    "    <signal name='LayoutUpdated'>"
    "      <arg type='u' name='revision' direction='out'/>"
    "      <arg type='i' name='parent' direction='out'/>"
    "    </signal>"
    "    <signal name='ItemActivationRequested'>"
    "      <arg type='i' name='id' direction='out'/>"
    "      <arg type='u' name='timestamp' direction='out'/>"
    "    </signal>"
    "  </interface>"
    "</node>";

static const GDBusInterfaceVTable item_vtable = {
    handle_item_method, item_get_property, NULL, { 0 }
};

static const GDBusInterfaceVTable menu_vtable = {
    handle_dbusmenu_method, menu_get_property, NULL, { 0 }
};

/* ---------------- stdin 状态行应用 ---------------- */

static void push_state_to_dbus(const char *state) {
    /* 图标与提示变更：IconPixmap/ToolTip 属性 + NewIcon/NewToolTip 信号 */
    if (!bus) return;
    g_dbus_connection_emit_signal(bus, NULL, "/StatusNotifierItem",
                                  "org.kde.StatusNotifierItem", "NewIcon",
                                  NULL, NULL);
    g_dbus_connection_emit_signal(bus, NULL, "/StatusNotifierItem",
                                  "org.kde.StatusNotifierItem", "NewToolTip",
                                  NULL, NULL);
    (void)state;
}

static void free_items(void) {
    for (guint i = 0; i < tray.n_items; i++) {
        g_free(tray.items[i].label);
        g_free(tray.items[i].action);
    }
    g_free(tray.items);
    tray.items = NULL;
    tray.n_items = 0;
}

static void apply_state_line(const char *line) {
    JVal *root = json_parse(line);
    if (!root || root->type != J_OBJ) { jfree_val(root); return; }  /* 畸形行整行丢弃 */
    JVal *v = jobj_get(root, "v");
    JVal *t = jobj_get(root, "type");
    JVal *s = jobj_get(root, "state");
    JVal *m = jobj_get(root, "menu");
    if (!v || v->type != J_NUM || (int)v->num != 1 ||
        !t || t->type != J_STR || strcmp(t->str, "state") != 0 ||
        !s || s->type != J_STR) {
        jfree_val(root);
        return;  /* 版本/类型不符 fail-soft（沿协议面） */
    }
    if (strcmp(s->str, "running") && strcmp(s->str, "degraded") &&
        strcmp(s->str, "stopped")) {
        jfree_val(root);
        return;  /* 三态闭合集外丢弃 */
    }

    gboolean state_changed = strcmp(tray.state, s->str) != 0;
    gboolean menu_changed = FALSE;

    if (m && m->type == J_ARR) {
        MenuItem *items = g_new0(MenuItem, m->arr->len);
        guint n = 0;
        for (guint i = 0; i < m->arr->len; i++) {
            JVal *it = g_ptr_array_index(m->arr, i);
            JVal *jid = jobj_get(it, "id");
            JVal *jlabel = jobj_get(it, "label");
            JVal *jaction = jobj_get(it, "action");
            if (!jid || jid->type != J_NUM || !jlabel || jlabel->type != J_STR ||
                !jaction || jaction->type != J_STR)
                continue;  /* 单项畸形跳过（其余项保留） */
            items[n].id = (gint64)jid->num;
            items[n].label = g_strdup(jlabel->str);
            items[n].action = g_strdup(jaction->str);
            n++;
        }
        if (n != tray.n_items)
            menu_changed = TRUE;
        else {
            for (guint i = 0; i < n; i++) {
                if (items[i].id != tray.items[i].id ||
                    strcmp(items[i].label, tray.items[i].label) ||
                    strcmp(items[i].action, tray.items[i].action)) {
                    menu_changed = TRUE;
                    break;
                }
            }
        }
        free_items();
        tray.items = items;
        tray.n_items = n;
    }

    g_strlcpy(tray.state, s->str, sizeof(tray.state));
    if (menu_changed) {
        tray.revision++;
        emit_layout_updated();
    }
    if (state_changed || menu_changed)
        push_state_to_dbus(tray.state);
    jfree_val(root);
}

static gboolean on_stdin(GIOChannel *ch, GIOCondition cond, gpointer data) {
    (void)data;
    if (cond & (G_IO_HUP | G_IO_ERR)) {
        g_main_loop_quit(loop);  /* stdin EOF：Python 侧随行退出耦合 */
        return FALSE;
    }
    gchar *line = NULL;
    gsize len = 0, term = 0;
    GIOStatus st = g_io_channel_read_line(ch, &line, &len, &term, NULL);
    if (st == G_IO_STATUS_NORMAL && line) {
        if (term) line[term] = '\0';
        if (strlen(line) <= 64 * 1024)  /* 行长预算（沿协议面） */
            apply_state_line(line);
        g_free(line);
    }
    return TRUE;
}

/* ---------------- bus 名持有与注册 ---------------- */

static void on_bus_acquired(GDBusConnection *conn, const gchar *name,
                            gpointer user_data) {
    (void)name; (void)user_data;
    bus = conn;
    GDBusNodeInfo *item_info = g_dbus_node_info_new_for_xml(item_xml, NULL);
    GDBusNodeInfo *menu_info = g_dbus_node_info_new_for_xml(menu_xml, NULL);
    GError *err = NULL;
    g_dbus_connection_register_object(conn, "/StatusNotifierItem",
                                      item_info->interfaces[0],
                                      &item_vtable, NULL, NULL, &err);
    if (err) { g_warning("item register: %s", err->message); g_clear_error(&err); }
    g_dbus_connection_register_object(conn, "/MenuBar",
                                      menu_info->interfaces[0],
                                      &menu_vtable, NULL, NULL, &err);
    if (err) { g_warning("menu register: %s", err->message); g_clear_error(&err); }
    g_dbus_node_info_unref(item_info);
    g_dbus_node_info_unref(menu_info);
}

static void register_with_watcher(GDBusConnection *conn) {
    if (!conn || !bus_name_owned) return;
    /* 向 watcher 注册（bus 名形态——appindicator 惯用） */
    g_dbus_connection_call(
        conn, "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
        "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
        g_variant_new("(s)", "org.atlasfabric.Tray"), NULL,
        G_DBUS_CALL_FLAGS_NONE, -1, NULL, NULL, NULL);
}

static void on_name_acquired(GDBusConnection *conn, const gchar *name,
                             gpointer user_data) {
    (void)name; (void)user_data;
    bus_name_owned = TRUE;
    register_with_watcher(conn);
}

static void on_watcher_appeared(GDBusConnection *conn, const gchar *name,
                                const gchar *name_owner, gpointer user_data) {
    (void)name; (void)name_owner; (void)user_data;
    register_with_watcher(conn);
}

static void on_name_lost(GDBusConnection *conn, const gchar *name,
                         gpointer user_data) {
    (void)conn; (void)name; (void)user_data;
    bus_name_owned = FALSE;
    g_warning("bus name lost — exiting");
    if (loop) g_main_loop_quit(loop);
}

int main(int argc, char **argv) {
    (void)argc; (void)argv;
    loop = g_main_loop_new(NULL, FALSE);

    GIOChannel *in = g_io_channel_unix_new(0);
    g_io_add_watch(in, G_IO_IN | G_IO_HUP | G_IO_ERR, on_stdin, NULL);
    g_io_channel_unref(in);

    guint owner = g_bus_own_name(G_BUS_TYPE_SESSION, "org.atlasfabric.Tray",
                                 G_BUS_NAME_OWNER_FLAGS_NONE,
                                 on_bus_acquired, on_name_acquired,
                                 on_name_lost, NULL, NULL);
    guint watcher = g_bus_watch_name(G_BUS_TYPE_SESSION,
                                     "org.kde.StatusNotifierWatcher",
                                     G_BUS_NAME_WATCHER_FLAGS_NONE,
                                     on_watcher_appeared, NULL, NULL, NULL);
    g_main_loop_run(loop);

    g_bus_unwatch_name(watcher);
    g_bus_unown_name(owner);
    free_items();
    return 0;
}
