"""La lune d'un profil LittleBigPlanet 3 (`bigfart<N>`) : la lire, et y poser des niveaux.

Repris du labo profil du 6 décembre 2026 (`profil/outils/profil_lbp.py`, SHA-256
`7024d434…`, et `sauvegarde_niveau.py`, SHA-256 `1f0482c9…`), sans changer le
format : seuls les chemins du labo sont devenus des paramètres. Le labo a lu
le format dans cwlib (`ennuo/toolkit` d6a2ef80) et l'écrivain de sauvegardes de
`uhwot/lbp_archive_dl` (MIT, ec305c4a) ; chaque partie nomme le Java ou le Rust
qu'elle suit. Ce qu'il a prouvé avec ce code (`profil/rapport.md` §5) :

- relire puis réécrire un `bigfart` écrit par le jeu redonne les mêmes octets
  de données ;
- un `bigfart` de 61 niveaux écrit par ce code se charge, ses niveaux se
  jouent, et le jeu le réécrit sans en perdre ni en changer aucun ;
- les emplacements que ce code fabrique depuis `dry.db` sont octet pour octet
  ceux que le jeu écrit pour un niveau qu'il importe lui-même.

Sous RPCS3, `bigfart` est une archive FAR4 en clair dont la racine est une
ressource `BPRb` (RBigProfile) ; sur PS3 les emplacements de la lune en sont le
dernier champ. Un niveau posé apporte sa fermeture entière (racine, icône et
toute dépendance SHA-1), que le jeu lit dans le profil.

Aucune salle ne charge ce module : l'outil des modèles (`modeles.py`) s'en sert.
"""

import hashlib
import sqlite3
import struct
import zlib
from pathlib import Path

M32 = 0xFFFFFFFF


class LuneError(ValueError):
    """Un profil ou un niveau que ce code ne sait pas lire ou ne doit pas écrire."""


# --- FAR4 -----------------------------------------------------------------------------------------
def lire_far4(data):
    n, magie = struct.unpack_from(">I4s", data, len(data) - 8)
    if magie != b"FAR4":
        raise ValueError(f"not FAR4: {magie!r}")
    hashinate = data[len(data) - 28 : len(data) - 8]
    fat = len(data) - 8 - 20 - 28 * n
    cle = fat - 0x84
    head, branche, uid = struct.unpack_from(">III", data, cle)
    copie_brut, root_type = struct.unpack_from(">II", data, cle + 12 + 40)
    root = data[cle + 12 + 40 + 8 + 12 : cle + 12 + 40 + 8 + 12 + 20]
    entrees = {}
    ordre = []
    for i in range(n):
        h = data[fat + 28 * i : fat + 28 * i + 20]
        off, taille = struct.unpack_from(">II", data, fat + 28 * i + 20)
        entrees[h] = data[off : off + taille]
        ordre.append(h)
    return {
        "head": head,
        "branche": branche,
        "uid": uid,
        "copie_brut": copie_brut,
        "root_type": root_type,
        "root": root,
        "entrees": entrees,
        "ordre": ordre,
        "hashinate": hashinate,
        "octets_donnees": cle,
    }


def ecrire_far4(k, entrees):
    arc = bytearray()
    fat = []
    for h in sorted(entrees):
        fat.append((h, len(arc), len(entrees[h])))
        arc += entrees[h]
    arc += b"\0" * ((4 - len(arc) % 4) % 4)
    arc += struct.pack(">III", k["head"], k["branche"], k["uid"]) + b"\0" * 40
    arc += struct.pack(">II", k["copie_brut"], k["root_type"]) + b"\0" * 12 + k["root"] + b"\0" * 40
    for h, o, t in fat:
        arc += h + struct.pack(">II", o, t)
    arc += b"\0" * 20 + struct.pack(">I", len(fat)) + b"FAR4"
    return bytes(arc)


# --- resources ------------------------------------------------------------------------------------
def lire_ressource(res):
    magie, head = res[:4], struct.unpack_from(">I", res, 4)[0]
    if magie[3:4] != b"b" or head < 0x189:
        raise ValueError(f"not a binary resource this tool handles: {magie!r} {head:#x}")
    depoff = struct.unpack_from(">I", res, 8)[0]
    p, bid, brev = 12, 0, 0
    if head >= 0x271:
        bid, brev = struct.unpack_from(">HH", res, 12)
        p = 16
    flags = 0
    if head >= 0x297 or (head == 0x272 and bid == 0x4C44 and brev >= 2):
        flags = res[p]
        p += 1
    comp = res[p]
    p += 1
    morceaux = None
    if comp:
        _un, n = struct.unpack_from(">HH", res, p)
        p += 4
        if n == 0:
            donnees = res[p:depoff]
            morceaux = 0
        else:
            tailles = [struct.unpack_from(">HH", res, p + 4 * i) for i in range(n)]
            p += 4 * n
            out = bytearray()
            for c, d in tailles:
                bloc = res[p : p + c]
                p += c
                out += bloc if c == d else zlib.decompress(bloc)
            donnees = bytes(out)
            morceaux = n
    else:
        donnees = res[p:depoff]
    n = struct.unpack_from(">I", res, depoff)[0]
    q, deps = depoff + 4, []
    for _ in range(n):
        f = res[q]
        q += 1
        g = h = None
        if f & 2:
            g = struct.unpack_from(">I", res, q)[0]
            q += 4
        if f & 1:
            h = res[q : q + 20]
            q += 20
        t = struct.unpack_from(">I", res, q)[0]
        q += 4
        deps.append((f, g, h, t))
    return {
        "magie": magie,
        "head": head,
        "bid": bid,
        "brev": brev,
        "flags": flags,
        "comp": comp,
        "morceaux": morceaux,
        "donnees": donnees,
        "deps": deps,
    }


def ecrire_ressource(r, donnees, deps, compresser=True):
    out = bytearray(r["magie"] + struct.pack(">II", r["head"], 0))
    if r["head"] >= 0x271:
        out += struct.pack(">HH", r["bid"], r["brev"])
    if r["head"] >= 0x297 or (r["head"] == 0x272 and r["bid"] == 0x4C44 and r["brev"] >= 2):
        out.append(r["flags"])
    out.append(1)
    if compresser and len(donnees) > 0:
        blocs = [donnees[i : i + 0x8000] for i in range(0, len(donnees), 0x8000)]
        comp = []
        for b in blocs:
            z = zlib.compress(b, 9)
            comp.append(z if len(z) < len(b) else b)
        out += struct.pack(">HH", 1, len(blocs))
        for b, z in zip(blocs, comp, strict=True):
            out += struct.pack(">HH", len(z), len(b))
        for z in comp:
            out += z
    else:
        out += struct.pack(">HH", 1, 0) + donnees
    struct.pack_into(">I", out, 8, len(out))
    out += struct.pack(">I", len(deps))
    for f, g, h, t in deps:
        out.append(f)
        if f & 2:
            out += struct.pack(">I", g)
        if f & 1:
            out += h
        out += struct.pack(">I", t)
    return bytes(out)


# --- compressed streams ---------------------------------------------------------------------------
class Lit:
    def __init__(self, data, p=0, comp=True):
        self.d, self.p, self.comp = data, p, comp

    def u8(self):
        v = self.d[self.p]
        self.p += 1
        return v

    def leb(self):
        v, s = 0, 0
        while True:
            b = self.d[self.p]
            self.p += 1
            v |= (b & 0x7F) << s
            s += 7
            if not b & 0x80:
                return v
            if s > 35:
                raise ValueError("leb128 too long")

    def u32(self):
        if self.comp:
            return self.leb() & M32
        v = struct.unpack_from(">I", self.d, self.p)[0]
        self.p += 4
        return v

    def s32(self):
        if self.comp:
            v = self.leb()
            return (v >> 1) ^ -(v & 1)
        v = struct.unpack_from(">i", self.d, self.p)[0]
        self.p += 4
        return v

    def f32(self):
        v = struct.unpack_from(">f", self.d, self.p)[0]
        self.p += 4
        return v

    def raw(self, n):
        if self.p + n > len(self.d):
            raise ValueError("past the end")
        v = self.d[self.p : self.p + n]
        self.p += n
        return v

    def wstr(self):
        n = self.s32()
        if not 0 <= n <= 4096:
            raise ValueError(f"wstr length {n}")
        return self.raw(2 * n).decode("utf-16-be")

    def str(self):
        n = self.s32()
        if not 0 <= n <= 4096:
            raise ValueError(f"str length {n}")
        return self.raw(n).decode("ascii")


class Ecr:
    def __init__(self, comp=True):
        self.b, self.comp = bytearray(), comp

    def u8(self, v):
        self.b.append(v & 0xFF)

    def leb(self, v):
        while True:
            x = v & 0x7F
            v >>= 7
            self.b.append(x | (0x80 if v else 0))
            if not v:
                return

    def u32(self, v):
        if self.comp:
            self.leb(v & M32)
        else:
            self.b += struct.pack(">I", v & M32)

    def s32(self, v):
        if self.comp:
            self.leb(((v << 1) ^ (v >> 31)) & M32)
        else:
            self.b += struct.pack(">i", v)

    def f32(self, v):
        self.b += struct.pack(">f", v)

    def raw(self, v):
        self.b += v

    def wstr(self, s):
        w = s.encode("utf-16-be")
        self.s32(len(w) // 2)
        self.raw(w)

    def str(self, s):
        b = s.encode("ascii", "replace")
        self.s32(len(b))
        self.raw(b)


# --- Slot (structs/slot/Slot.java) ----------------------------------------------------------------
def _desc_lire(r, v):
    h, g = (2, 1) if v < 0x191 else (1, 2)
    f = r.u8()
    if f == 0:
        return None
    if f & ~3:
        raise ValueError(f"descriptor flag {f}")
    out = {}
    if f & g:
        out["guid"] = r.u32()
    if f & h:
        out["sha1"] = r.raw(20).hex()
    return out


def _desc_ecrire(w, v, d):
    h, g = (2, 1) if v < 0x191 else (1, 2)
    if not d:
        w.u8(0)
        return
    f = (g if "guid" in d else 0) | (h if "sha1" in d else 0)
    w.u8(f)
    if "guid" in d:
        w.u32(d["guid"])
    if "sha1" in d:
        w.raw(bytes.fromhex(d["sha1"]))


def slot_lire(r, head):
    v, sv_ = head & 0xFFFF, (head >> 16) & 0xFFFF
    s = {"id": [r.u32(), r.u32()]}
    s["root"] = _desc_lire(r, v)
    if sv_ >= 0x145:
        s["adventure"] = _desc_lire(r, v)
    s["icon"] = _desc_lire(r, v)
    s["location"] = [r.f32() for _ in range(4)]
    lp = v < 0x234
    if lp and r.u32() != 16:
        raise ValueError("onlineid prefix")
    s["author_id"] = r.raw(16).rstrip(b"\0").decode("ascii", "replace")
    s["author_term"] = r.u8()
    if lp and r.u32() != 3:
        raise ValueError("onlineid dummy prefix")
    s["author_dummy"] = r.raw(3).hex()
    if v >= 0x13B:
        s["author_name"] = r.wstr()
    if v >= 0x183:
        s["translation_tag"] = r.str()
    s["name"] = r.wstr()
    s["description"] = r.wstr()
    s["primary_link"] = [r.u32(), r.u32()]
    if v >= 0x134:
        s["group"] = [r.u32(), r.u32()]
    s["locked"] = r.u8()
    if v > 0x237:
        s["shareable"] = r.u8()
        s["background_guid"] = r.u32()
    if v >= 0x333:
        s["planet_decorations"] = _desc_lire(r, v)
    if v < 0x188:
        s["unknown_188"] = r.u8()
    if v > 0x1DE:
        s["developer_level_type"] = r.u32()
    else:
        s["side_mission"] = r.u8()
    if 0x1AD < v < 0x1B9:
        s["unknown_1ad"] = r.u8()
    if 0x1B8 < v < 0x36C:
        s["game_progression_state"] = r.u32()
    if v <= 0x2C3:
        return s
    if v >= 0x33C:
        n = r.u32()
        if n > 64:
            raise ValueError("labels")
        s["labels"] = [[r.u32(), r.u32()] for _ in range(n)]
    if v >= 0x2EA:
        n = r.u32()
        if n > 64:
            raise ValueError("collectabubbles")
        s["bubbles_required"] = [[_desc_lire(r, v), r.u32()] for _ in range(n)]
    if v >= 0x2F4:
        n = r.u32()
        if n > 64:
            raise ValueError("collectabubbles")
        s["bubbles_contained"] = [[_desc_lire(r, v), r.u32()] for _ in range(n)]
    if v >= 0x352:
        s["sub_level"] = r.u8()
    if v < 0x3D0:
        return s
    s["min_players"] = r.u8()
    s["max_players"] = r.u8()
    if sv_ >= 0x215:
        s["enforce_minmax"] = r.u8()
    s["move_recommended"] = r.u8()
    if v >= 0x3E9:
        s["cross_compatible"] = r.u8()
    if v >= 0x3D1:
        s["show_on_planet"] = r.u8()
    if v >= 0x3D2:
        s["lives_override"] = r.u8()
    if head >> 16 == 0:
        return s
    if sv_ >= 0x12:
        s["game_mode"] = r.u8()
    if sv_ >= 0xD2:
        s["game_kit"] = r.u8()
    if sv_ >= 0x11B:
        s["entrance_name"] = r.wstr()
        s["original_slot_id"] = [r.u32(), r.u32()]
    if sv_ >= 0x153:
        s["badge_size"] = r.u8()
    if sv_ >= 0x192:
        s["local_path"] = r.str()
        if sv_ >= 0x206:
            s["thumb_path"] = r.str()
    return s


def slot_ecrire(w, head, s):
    v, sv_ = head & 0xFFFF, (head >> 16) & 0xFFFF
    w.u32(s["id"][0])
    w.u32(s["id"][1])
    _desc_ecrire(w, v, s["root"])
    if sv_ >= 0x145:
        _desc_ecrire(w, v, s.get("adventure"))
    _desc_ecrire(w, v, s["icon"])
    for x in s["location"]:
        w.f32(x)
    lp = v < 0x234
    if lp:
        w.u32(16)
    a = s["author_id"].encode()[:16]
    w.raw(a + b"\0" * (16 - len(a)))
    w.u8(s.get("author_term", 0))
    if lp:
        w.u32(3)
    w.raw(bytes.fromhex(s.get("author_dummy", "000000")))
    if v >= 0x13B:
        w.wstr(s["author_name"])
    if v >= 0x183:
        w.str(s.get("translation_tag", ""))
    w.wstr(s["name"])
    w.wstr(s["description"])
    w.u32(s["primary_link"][0])
    w.u32(s["primary_link"][1])
    if v >= 0x134:
        w.u32(s["group"][0])
        w.u32(s["group"][1])
    w.u8(s["locked"])
    if v > 0x237:
        w.u8(s["shareable"])
        w.u32(s["background_guid"])
    if v >= 0x333:
        _desc_ecrire(w, v, s.get("planet_decorations"))
    if v < 0x188:
        w.u8(s.get("unknown_188", 0))
    if v > 0x1DE:
        w.u32(s["developer_level_type"])
    else:
        w.u8(s.get("side_mission", 0))
    if 0x1AD < v < 0x1B9:
        w.u8(s.get("unknown_1ad", 0))
    if 0x1B8 < v < 0x36C:
        w.u32(s.get("game_progression_state", 0))
    if v <= 0x2C3:
        return
    if v >= 0x33C:
        w.u32(len(s["labels"]))
        for k, o in s["labels"]:
            w.u32(k)
            w.u32(o)
    if v >= 0x2EA:
        w.u32(len(s["bubbles_required"]))
        for d, c in s["bubbles_required"]:
            _desc_ecrire(w, v, d)
            w.u32(c)
    if v >= 0x2F4:
        w.u32(len(s["bubbles_contained"]))
        for d, c in s["bubbles_contained"]:
            _desc_ecrire(w, v, d)
            w.u32(c)
    if v >= 0x352:
        w.u8(s["sub_level"])
    if v < 0x3D0:
        return
    w.u8(s["min_players"])
    w.u8(s["max_players"])
    if sv_ >= 0x215:
        w.u8(s.get("enforce_minmax", 0))
    w.u8(s.get("move_recommended", 0))
    if v >= 0x3E9:
        w.u8(s.get("cross_compatible", 0))
    if v >= 0x3D1:
        w.u8(s.get("show_on_planet", 1))
    if v >= 0x3D2:
        w.u8(s.get("lives_override", 0))
    if head >> 16 == 0:
        return
    if sv_ >= 0x12:
        w.u8(s.get("game_mode", 0))
    if sv_ >= 0xD2:
        w.u8(s.get("game_kit", 0))
    if sv_ >= 0x11B:
        w.wstr(s.get("entrance_name", ""))
        o = s.get("original_slot_id", [0, 0])
        w.u32(o[0])
        w.u32(o[1])
    if sv_ >= 0x153:
        w.u8(s.get("badge_size", 1))
    if sv_ >= 0x192:
        w.str(s.get("local_path", ""))
        if sv_ >= 0x206:
            w.str(s.get("thumb_path", ""))


def lune_lire(donnees, head, p, comp=True):
    r = Lit(donnees, p, comp)
    n = r.u32()
    slots = []
    for _ in range(n):
        cle = [r.u32(), r.u32()]
        s = slot_lire(r, head)
        slots.append({"cle": cle, **s})
    return slots, r.p


def trouver_lune(donnees, head, comp=True):
    """First start p whose moon-slot parse (count >= 1) ends exactly at the end of the data;
    else, a final 0."""
    for p in range(len(donnees)):
        try:
            n = Lit(donnees, p, comp).u32()
            if not 1 <= n <= 4096:
                continue
            slots, fin = lune_lire(donnees, head, p, comp)
        except (ValueError, IndexError, UnicodeDecodeError, struct.error):
            continue
        if fin == len(donnees):
            return p, slots
    if donnees and donnees[-1] == 0:
        return len(donnees) - 1, []
    raise ValueError("no moon-slot list ends the data")


# --- labels.rs:1-34 (lams) and :36-170 ------------------------------------------------------------
def lams(tag):
    t = tag.encode()
    m64 = (1 << 64) - 1
    v0, v1 = 0, 0xC8509800
    for i in range(31, -1, -1):
        v0 = (v0 * 0x1B + (t[i] if i < len(t) else 0x20)) & m64
    if len(t) > 32:
        v1 = 0
        for i in range(63, 31, -1):
            v1 = (v1 * 0x1B + (t[i] if i < len(t) else 0x20)) & m64
    return (v0 + v1 * 0xDEADBEEF) & m64 & M32


LABELS = [
    lams("LABEL_" + n)
    for n in [
        "SinglePlayer",
        "RPG",
        "Multiplayer",
        "SINGLE_PLAYER",
        "Musical",
        "Artistic",
        "Funny",
        "Scary",
        "Easy",
        "Challenging",
        "Long",
        "Quick",
        "Time_Trial",
        "Seasonal",
        "16_Bit",
        "8_Bit",
        "Homage",
        "Technology",
        "Pinball",
        "Movie",
        "Sticker_Gallery",
        "Costume_Gallery",
        "Music_Gallery",
        "Prop_Hunt",
        "Hide_And_Seek",
        "Hangout",
        "Driving",
        "Defence",
        "Party_Game",
        "Mini_Game",
        "Card_Game",
        "Board_Game",
        "Arcade_Game",
        "Social",
        "Sci_Fi",
        "3rd_Person",
        "1st_Person",
        "CO_OP",
        "TOP_DOWN",
        "Retro",
        "Tutorial",
        "SurvivalChallenge",
        "Strategy",
        "Story",
        "Sports",
        "Shooter",
        "Race",
        "Platform",
        "Puzzle",
        "Gallery",
        "Fighter",
        "Competitive",
        "Cinematic",
        "FLOATY_FLUID_NAME",
        "HOVERBOARD_NAME",
        "SPRINGINATOR",
        "SACKPOCKET",
        "QUESTS",
        "INTERACTIVE_STREAM",
        "WALLJUMP",
        "MEMORISER",
        "HEROCAPE",
        "ATTRACT_TWEAK",
        "ATTRACT_GEL",
        "Paint",
        "Movinator",
        "Brain_Crane",
        "Water",
        "Vehicles",
        "Sackbots",
        "PowerGlove",
        "Paintinator",
        "LowGravity",
        "MagicBag",
        "JumpPads",
        "GrapplingHook",
        "Glitch",
        "Explosives",
        "DirectControl",
        "Collectables",
        "CREATED_CHARACTERS",
        "SACKBOY",
        "SWOOP",
        "TOGGLE",
        "ODDSOCK",
    ]
]


# --- resource_parse.rs:74-149: header, revision, SHA-1 dependencies -------------------------------
def entete(res):
    """(method, (head, branch_id, branch_rev) or None, [(kind, value, type)])."""
    typ, meth = res[:3], res[3:4]
    if meth not in (b"b", b"e"):
        return meth, None, []
    head = struct.unpack_from(">I", res, 4)[0]
    deps, pos = [], 8
    if head >= 0x109:
        off = struct.unpack_from(">I", res, 8)[0]
        pos = 12
        n = struct.unpack_from(">I", res, off)[0]
        p = off + 4
        for _ in range(n):
            k = res[p]
            p += 1
            if k == 0:
                p += 4
                continue
            if k == 1:
                deps.append(("sha1", res[p : p + 20], struct.unpack_from(">I", res, p + 20)[0]))
                p += 24
            elif k == 2:
                deps.append(
                    (
                        "guid",
                        struct.unpack_from(">I", res, p)[0],
                        struct.unpack_from(">I", res, p + 4)[0],
                    )
                )
                p += 8
            else:
                raise ValueError("invalid type in dependency table")
    bid = brev = 0
    if typ != b"SMH" and head >= 0x271:
        bid, brev = struct.unpack_from(">HH", res, pos)
    return meth, (head, bid, brev), deps


# --- Crater.java (cwlib d6a2ef80) : la position de chaque cratère de la lune LBP3 -----------------
#: `SLOT_<n>_LBP3`, n de 0 à 81, recopiés du Java (SHA-256 de Crater.java : 1e820b21…).
#: Le jeu a écrit ces vecteurs exacts, avec w = 0, pour les niveaux qu'il a importés au labo
#: profil (t2).
CRATERES_LBP3 = (
    (0.22778413, -0.8169135, -0.5298743),
    (0.4678959, 0.87881374, 0.09359398),
    (0.777997, 0.610497, 0.148371),
    (0.3390612, -0.8742445, -0.3474682),
    (0.12523201, -0.9050611, -0.40642506),
    (0.17382409, -0.95636547, -0.23484112),
    (0.37352908, -0.91859126, -0.12909803),
    (0.5248221, -0.8119892, -0.25541207),
    (0.5248129, -0.74482983, -0.41206792),
    (-0.041708987, -0.32910192, 0.9433728),
    (0.11623898, -0.19960797, 0.9729569),
    (0.053192973, 0.025618987, 0.99825555),
    (-0.5848139, -0.03537499, -0.81039584),
    (-0.29595807, 0.92773426, -0.22741605),
    (-0.09560399, 0.9576028, -0.27176595),
    (0.8138356, 0.53664476, -0.22289892),
    (0.58721685, 0.7002269, -0.40602794),
    (0.7134027, 0.60602474, -0.35183886),
    (0.4924268, 0.8124397, -0.3121819),
    (0.46152917, 0.8812123, -0.102253035),
    (0.64410996, 0.7576859, 0.10504498),
    (0.813017, 0.58145, -0.030317),
    (0.4763743, 0.3434002, 0.8094095),
    (0.62834, 0.34902, 0.695251),
    (0.9767195, -0.14132607, -0.16138807),
    (0.98970294, -0.018697998, -0.14190999),
    (0.96940535, -0.2348231, -0.07149502),
    (0.9994955, 0.025358012, -0.019124009),
    (0.99357015, -0.06181501, 0.09485401),
    (0.6593018, 0.73002976, -0.17993794),
    (-0.69867504, -0.32301602, -0.63836807),
    (0.51312673, 0.5000767, 0.69758457),
    (-0.55164087, -0.21482195, -0.8059429),
    (-0.56181186, -0.49182987, -0.6651848),
    (-0.4477672, -0.08849304, -0.88976043),
    (-0.20835088, 0.8911815, 0.4029708),
    (-0.11301704, 0.8784243, -0.4643252),
    (0.08895204, -0.7097124, 0.6988534),
    (-0.9445418, -0.050015993, 0.32455993),
    (0.74562633, -0.1843541, -0.6403553),
    (-0.31536397, -0.19392496, -0.9289449),
    (0.85473895, -0.010594999, 0.5189499),
    (-0.9766321, -0.20016304, -0.078259006),
    (-0.9172905, -0.39529023, -0.04820503),
    (-0.91303694, -0.38422298, -0.13687998),
    (-0.9418622, -0.33555508, 0.017276004),
    (-0.9491289, -0.30334398, -0.08447899),
    (-0.92981476, -0.31520292, -0.18997796),
    (-0.95851827, -0.23114106, -0.16678305),
    (-0.9693676, -0.2455579, 0.005259998),
    (0.28622508, -0.36067012, -0.8876893),
    (-0.316601, 0.852023, -0.416918),
    (-0.7317929, -0.6429439, -0.22605798),
    (-0.8620861, 0.50048107, 0.07953801),
    (-0.35759908, -0.8473742, 0.39253008),
    (0.09271405, 0.6559274, 0.74910843),
    (-0.690833, -0.132761, -0.710721),
    (0.48501617, 0.19240208, -0.8530773),
    (0.23542188, -0.9010166, 0.3643428),
    (-0.18722709, -0.12533206, 0.97428846),
    (0.97940934, -0.19448908, 0.05414302),
    (0.7533981, 0.26474202, -0.6019161),
    (0.9250968, 0.25169894, 0.28432995),
    (-0.54199266, 0.41537574, -0.7305525),
    (0.39728823, -0.7529645, -0.5246013),
    (-0.48730212, -0.3744961, -0.78885317),
    (-0.4388629, 0.5225128, -0.73101276),
    (-0.5598222, 0.5301392, -0.63682926),
    (-0.3145371, -0.38218415, -0.8689083),
    (-0.75691617, -0.24991706, 0.60383713),
    (-0.6758379, -0.25107795, 0.6929669),
    (-0.6971328, -0.13262197, 0.7045688),
    (-0.7775172, -0.13172904, 0.6149101),
    (-0.5378789, -0.74035084, 0.40319592),
    (-0.4347799, -0.88440377, 0.16969496),
    (-0.5762558, -0.7797927, 0.2446479),
    (-0.2941059, -0.9257966, 0.23749189),
    (-0.9226437, 0.3269559, -0.20451994),
    (-0.844277, 0.521593, -0.123033),
    (-0.94591147, 0.31479314, 0.078466035),
    (-0.97560966, 0.20564793, -0.076776974),
    (0.83252716, -0.5501321, 0.06521601),
)


def info_niveau(archive: Path, niveau: int) -> dict:
    """La ligne d'un niveau dans `dry.db` (db.rs:79-165 de lbp_archive_dl), en lecture seule."""
    con = sqlite3.connect(f"file:{archive}?mode=ro&immutable=1", uri=True)
    try:
        r = con.execute(
            "SELECT name, description, npHandle, rootLevel, icon, game, initiallyLocked, "
            "isSubLevel, background, shareable, authorLabels, leveltype, minPlayers, maxPlayers, "
            "isAdventurePlanet, "
            "heartCount FROM slot WHERE id = ?",
            (niveau,),
        ).fetchall()
    finally:
        con.close()
    if len(r) != 1:
        raise LuneError(f"niveau {niveau}: {len(r)} lignes dans l'archive")
    (
        nom,
        desc,
        np,
        racine,
        icone,
        jeu,
        verrou,
        sous,
        fond,
        partage,
        etiq,
        ltype,
        mini,
        maxi,
        aventure,
        coeurs,
    ) = r[0]
    if racine is None or len(racine) != 20:
        raise LuneError(f"niveau {niveau}: rootLevel n'est pas un SHA-1")
    if len(icone or b"") == 20:
        ic = ("sha1", bytes(icone))
    elif len(icone or b"") == 4:
        ic = ("guid", struct.unpack(">I", icone)[0])
    elif not icone:
        ic = ("guid", 0)
    else:
        raise LuneError(f"niveau {niveau}: icône illisible dans l'archive")
    labels = []
    if etiq:
        bits = [(etiq[i // 8] >> (i % 8)) & 1 for i in range(len(etiq) * 8)]  # bitvec Lsb0
        labels = [k for i, k in enumerate(LABELS) if i < len(bits) and bits[i]]
    if ltype not in (None, "versus", "cutscene"):
        raise LuneError(f"niveau {niveau}: leveltype inconnu")
    return {
        "id": niveau,
        "nom": nom or "",
        "description": desc or "",
        "np": np,
        "racine": bytes(racine),
        "icone": ic,
        "jeu": ("lbp1", "lbp2", "lbp3")[jeu],
        "verrou": verrou == 1,
        "sous_niveau": sous == 1,
        "fond": None if fond is None else fond & M32,
        "partageable": partage == 1,
        "etiquettes": labels,
        "type": ltype or "cooperative",
        "mini": mini,
        "maxi": maxi,
        "aventure": aventure == 1,
        "coeurs": coeurs,
    }


def chemin_magasin(magasin: Path, h: bytes) -> Path:
    x = h.hex()
    return magasin / f"dry23r{x[0]}" / x[:2] / x[2:4] / x


def lire_du_magasin(magasin: Path, h: bytes) -> bytes | None:
    """Une ressource du magasin, son SHA-1 vérifié contre son nom ; rien si elle n'y est pas."""
    p = chemin_magasin(magasin, h)
    if not p.is_file():
        return None
    data = p.read_bytes()
    if hashlib.sha1(data, usedforsecurity=False).digest() != h:
        raise LuneError(f"{p}: le SHA-1 diffère du nom")
    return data


def fermeture(
    magasin: Path, racine: bytes, icone: bytes | None
) -> tuple[dict[bytes, bytes], list[str]]:
    """resource_dl.rs:142-189 et :191-209 : la racine et l'icône, puis chaque dépendance SHA-1."""
    vus, res, manquants, pile = set(), {}, [], [racine] + ([icone] if icone else [])
    while pile:
        h = pile.pop()
        if h in vus:
            continue
        vus.add(h)
        data = lire_du_magasin(magasin, h)
        if data is None:
            manquants.append(h.hex())
            continue
        res[h] = data
        _, _, deps = entete(data)
        pile.extend(v for k, v, _ in deps if k == "sha1")
    return res, manquants


def slot_du_niveau(info: dict, numero: int, planet_guid: int | None) -> dict:
    """L'emplacement que le jeu écrit pour un niveau qu'il importe (labo profil, t2) : le Slot de la
    sauvegarde (slot_list.rs), avec l'identifiant (USER_CREATED_STORED_LOCAL = 2, le numéro du
    cratère), la position du cratère, background_guid 0, planet_decorations = le GUID du profil, et
    game_mode 0 même pour un niveau versus, comme le jeu l'a écrit pour les six niveaux de t2."""
    icon = (
        {"sha1": info["icone"][1].hex()}
        if info["icone"][0] == "sha1"
        else {"guid": info["icone"][1]}
    )
    x, y, z = CRATERES_LBP3[numero]
    return {
        "id": [2, numero],
        "root": {"sha1": info["racine"].hex()},
        "adventure": None,
        "icon": icon,
        "location": [x, y, z, 0.0],
        "author_id": info["np"],
        "author_term": 0,
        "author_dummy": "000000",
        "author_name": info["np"],
        "translation_tag": "",
        "name": info["nom"],
        "description": info["description"],
        "primary_link": [0, 0],
        "group": [0, 0],
        "locked": int(info["verrou"]),
        "shareable": int(info["partageable"]),
        "background_guid": 0,
        "planet_decorations": {"guid": planet_guid} if planet_guid is not None else None,
        "developer_level_type": {"cooperative": 0, "versus": 6, "cutscene": 7}[info["type"]],
        "labels": [[k, i] for i, k in enumerate(info["etiquettes"])],
        "bubbles_required": [[None, 0]] * 3,
        "bubbles_contained": [],
        "sub_level": int(info["sous_niveau"]),
        "min_players": info["mini"] if info["mini"] is not None else 1,
        "max_players": info["maxi"] if info["maxi"] is not None else 4,
        "enforce_minmax": 0,
        "move_recommended": 0,
        "cross_compatible": 0,
        "show_on_planet": 1,
        "lives_override": 0,
        "game_mode": 0,
        "game_kit": 0,
        "entrance_name": "",
        "original_slot_id": [0, 0],
        "badge_size": 1,
        "local_path": "",
        "thumb_path": "",
    }


def lire(octets: bytes):
    """Le FAR4, sa ressource racine, le début de la lune dans les données, et les emplacements."""
    f = lire_far4(octets)
    r = lire_ressource(f["entrees"][f["root"]])
    p, slots = trouver_lune(r["donnees"], r["head"], bool(r["flags"] & 1))
    return f, r, p, slots


def reecrire(f, r, p, slots, entrees):
    """Un nouveau bigfart : les données BPRb jusqu'à la lune, les emplacements, et la table des
    dépendances refaite comme le jeu la range (icônes type 1, puis racines type 9, chacune triée par
    empreinte, puis les GUID gardés)."""
    w = Ecr(bool(r["flags"] & 1))
    w.u32(len(slots))
    for s in slots:
        w.u32(s["id"][0])
        w.u32(s["id"][1])
        slot_ecrire(w, r["head"], s)
    donnees = r["donnees"][:p] + bytes(w.b)
    icones = sorted(
        {bytes.fromhex(s["icon"]["sha1"]) for s in slots if s.get("icon") and "sha1" in s["icon"]}
    )
    racines = sorted(
        {bytes.fromhex(s["root"]["sha1"]) for s in slots if s.get("root") and "sha1" in s["root"]}
    )
    autres = [d for d in r["deps"] if not (d[0] == 1 and d[3] in (1, 9))]
    deps = [(1, None, h, 1) for h in icones] + [(1, None, h, 9) for h in racines] + autres
    bpr = ecrire_ressource(r, donnees, deps, compresser=True)
    h = hashlib.sha1(bpr, usedforsecurity=False).digest()
    e = {k: v for k, v in entrees.items() if k != f["root"]}
    e[h] = bpr
    k = dict(f)
    k["root"] = h
    return ecrire_far4(k, e)


def poser(octets: bytes, archive: Path, magasin: Path, niveaux: list[int]) -> tuple[bytes, dict]:
    """Pose `niveaux` sur une lune VIDE, cratères 0, 1, 2... dans l'ordre donné.

    Refuse une lune qui a déjà des emplacements (un modèle part d'un profil neuf),
    plus de 82 niveaux (le nombre de cratères), et tout niveau dont un fichier de
    la fermeture manque au magasin : au labo, une texture absente a donné « Failed
    to load level ». Rend les octets du nouveau bigfart et un résumé.
    """
    if len(niveaux) > len(CRATERES_LBP3):
        raise LuneError(f"{len(niveaux)} niveaux pour {len(CRATERES_LBP3)} cratères")
    f, r, p, slots = lire(octets)
    if slots:
        raise LuneError(f"la lune du profil source a déjà {len(slots)} emplacements")
    planet = next((d[1] for d in r["deps"] if d[0] == 2 and d[3] == 9), None)
    entrees = dict(f["entrees"])
    nouveaux, ajoutes = [], 0
    for numero, niveau in enumerate(niveaux):
        info = info_niveau(archive, niveau)
        if info["aventure"]:
            raise LuneError(f"niveau {niveau}: une aventure ne va pas sur la lune")
        icone = info["icone"][1] if info["icone"][0] == "sha1" else None
        res, manquants = fermeture(magasin, info["racine"], icone)
        if manquants:
            raise LuneError(f"niveau {niveau}: {len(manquants)} fichiers absents du magasin")
        for h, d in res.items():
            if h not in entrees:
                entrees[h] = d
                ajoutes += 1
        nouveaux.append(slot_du_niveau(info, numero, planet))
    sortie = reecrire(f, r, p, nouveaux, entrees)
    resume = {
        "emplacements": len(nouveaux),
        "ressources_ajoutees": ajoutes,
        "entrees_far4": len(entrees),
        "octets": len(sortie),
    }
    return sortie, resume
