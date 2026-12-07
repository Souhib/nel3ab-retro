"""Le profil local de LittleBigPlanet 1 et 2 (`littlefart<N>`) : le lire, poser un champ, le
réécrire.

Repris du labo menus du 6 décembre 2026 (`menus/outils/profil_local.py`, SHA-256
`49385343…`) sans changer le format : les fonctions qui lisaient les sources de
cwlib du labo et la ligne de commande sont retirées, `poser` lève une erreur
au lieu de quitter, et `jamais_connecte` est ajouté. Au labo, les 7 profils
écrits par les jeux se relisent et se réécrivent octet pour octet, et la
retouche d'un seul champ a ouvert les menus du pod (`menus/rapport.md` §2, §6).
Aucune salle ne charge ce module : l'outil des modèles (`modeles.py`) s'en sert.

Ce qui suit est la description du labo, en anglais comme il l'a écrite.

Read and write the LittleBigPlanet local profile (RLocalProfile) that LBP1 and LBP2 keep, under
RPCS3, in
dev_hdd0/game/<TITLE>_USER1/USRDIR/littlefart<N>.

Written on 2026-12-06 for the lab lbp-niveaux/menus. Every format rule below follows cwlib, the
library of
ennuo/toolkit at commit d6a2ef80b5a09999f08f23a803b516096055e5c9. The copies and their SHA-256 list
are in
../sources/cwlib-d6a2ef80/ and ../sources/cwlib-d6a2ef80.sha256. Paths below are relative to that
folder.

Layers, outside in:
  1. littlefart is a FAR4 save archive (types/archives/SaveArchive.java:126-240 read, :262-298
  key, :352-456
     build): entry data, padding to 4 bytes, the 0x84-byte save key (head, branch, local user,
     ten deprecated
     ints, "copied" as a padded int, root type, three deprecated ints, root SHA-1, ten
     deprecated ints), the
     FAT (SHA-1, offset, size per entry), the 20-byte hashinate, the entry count, "FAR4". The
     key is kept as
     raw bytes here: the games write non-zero values where cwlib writes zeros (see recherche/).
  2. The root entry is an "IPRe" resource: type IPR = LOCAL_PROFILE (enums/ResourceType.java:50),
  method "e"
     = ENCRYPTED_BINARY (enums/SerializationType.java:8). Header and dependency table:
     types/SerializedResource.java:113-174 (read), :378-503 (write). The payload size is
     written, then the
     payload is XXTEA-encrypted with Crypto.TEA_KEY (util/Crypto.java:45, :81-153), left-padded
     to 4 bytes.
  3. The payload is the zlib chunk stream (util/Compressor.java:73-107 read, :116-140 write): u16
  1, u16 chunk
     count, (u16 compressed, u16 plain) per chunk, then the chunks of at most 0x8000 plain bytes.
     The games' chunks are reproduced exactly by zlib level 1, window bits 14, memLevel 7,
     default strategy
     (measured on 2026-12-06 on this machine's zlib 1.3; see recherche/). cwlib itself uses level 9.
  4. The plain data is RLocalProfile.serialize (resources/RLocalProfile.java:380-883) with the
  resource's
     compression flags (7 for both games: LEB128 integers, byte-plane int vectors, masked matrices;
     io/streams/MemoryInputStream.java and MemoryOutputStream.java).

The serializer here keeps every value as read (raw integers, raw enum numbers, raw flag bytes,
back-references
by id), so that writing an unchanged profile gives the same bytes. Where cwlib would normalise a
value on
write (StringLookupTable.sort, InventoryObjectType flags, empty UserCreatedDetails,
Discovered/Unlocked forced
to false in PlayedLevelData), this tool does not.

Tested revisions: LBP1 GOTY 1.30 writes head 0x272, branch 0x4c44 revision 0x17 (Leerdammer); LBP2
1.33 writes
head 0x3f8. Other revisions follow the same Java conditions but have not been tested; LBP3 and Vita
fields
raise an error.

Usage:
  python3 -I -B profil_local.py lire <littlefart> [--json out.json]     whole profile as JSON
  python3 -I -B profil_local.py champs <littlefart>...                 the fields that could gate
  the pod menu
  python3 -I -B profil_local.py aller-retour <littlefart>...           parse then write, compare
  bytes per layer
  python3 -I -B profil_local.py ecart <littlefart A> <littlefart B>    top-level fields that differ
  python3 -I -B profil_local.py poser <in> <out> champ=valeur [...]    set top-level integer
  fields, write a file
"""

import hashlib
import json
import math
import struct
import zlib
from pathlib import Path

M32 = 0xFFFFFFFF
M64 = 0xFFFFFFFFFFFFFFFF
TEA_KEY = (0x1B70CBD, 0x149607D6, 0x7F94DD5, 0x10DB8CA0)  # util/Crypto.java:45
DELTA = 0x9E3779B9  # util/Crypto.java:55
LD_ID, LD_HEAD = 0x4C44, 0x272  # enums/Branch.java:14, enums/Revisions.java:550
# zlib parameters that reproduce the games' chunks byte for byte (measured 2026-12-06, see module
# docstring).
ZLIB_NIVEAU, ZLIB_FENETRE, ZLIB_MEMOIRE = 1, 14, 7


class ProfilError(ValueError):
    pass


# --- XXTEA, util/Crypto.java:81-153 ---------------------------------------------------------------
def xxtea(donnees, dechiffrer, k=TEA_KEY):
    """cwlib's XXTEA on big-endian words (key Crypto.TEA_KEY unless given). The input is
    left-padded with zeros to a multiple of 4 (:97-104)."""
    if len(donnees) % 4:
        donnees = b"\0" * (4 - len(donnees) % 4) + donnees
    n = len(donnees) // 4
    v = list(struct.unpack(f">{n}I", donnees))
    if n < 2:
        return donnees
    q = 6 + 52 // n

    def mx(s, y, z, p, e):
        return ((((z >> 5) ^ ((y << 2) & M32)) + ((y >> 3) ^ ((z << 4) & M32))) & M32) ^ (
            ((s ^ y) + (k[(p & 3) ^ e] ^ z)) & M32
        )

    if dechiffrer:
        s = (q * DELTA) & M32
        y = v[0]
        while s:
            e = (s >> 2) & 3
            for p in range(n - 1, 0, -1):
                z = v[p - 1]
                v[p] = (v[p] - mx(s, y, z, p, e)) & M32
                y = v[p]
            z = v[n - 1]
            v[0] = (v[0] - mx(s, y, z, 0, e)) & M32
            y = v[0]
            s = (s - DELTA) & M32
    else:
        s = 0
        z = v[n - 1]
        for _ in range(q):
            s = (s + DELTA) & M32
            e = (s >> 2) & 3
            for p in range(n - 1):
                y = v[p + 1]
                v[p] = (v[p] + mx(s, y, z, p, e)) & M32
                z = v[p]
            y = v[0]
            v[n - 1] = (v[n - 1] + mx(s, y, z, n - 1, e)) & M32
            z = v[n - 1]
    return struct.pack(f">{n}I", *v)


# --- FAR4, types/archives/SaveArchive.java --------------------------------------------------------
TAILLE_CLE = 0x84  # 0x80 + 4 for FAR4's branch description, SaveArchive.java:178-181


def lire_far4(data):
    if len(data) < 8 + 20 + TAILLE_CLE:
        raise ProfilError("file too short for FAR4")
    n, magie = struct.unpack_from(">I4s", data, len(data) - 8)
    if magie != b"FAR4":
        raise ProfilError(f"not FAR4: {magie!r}")
    fat = len(data) - 8 - 20 - 28 * n  # SaveArchive.java:174-175
    cle = fat - TAILLE_CLE
    if cle < 0:
        raise ProfilError("FAT larger than the file")
    entrees = []
    for i in range(n):
        h = data[fat + 28 * i : fat + 28 * i + 20]
        off, taille = struct.unpack_from(">II", data, fat + 28 * i + 20)
        if off + taille > cle:
            raise ProfilError(f"entry {i} past the key")
        entrees.append(
            {"sha1": h, "off": off, "taille": taille, "octets": data[off : off + taille]}
        )
    par_offset = sorted(entrees, key=lambda e: e["off"])
    fin = 0
    for e in par_offset:
        if e["off"] != fin:
            raise ProfilError(f"gap or overlap before offset {e['off']} (expected {fin})")
        fin += e["taille"]
    bourrage = data[fin:cle]
    if len(bourrage) != (4 - fin % 4) % 4 or any(bourrage):
        raise ProfilError(f"padding before the key is {bourrage.hex()}, not zeros to 4 bytes")
    k = data[cle:fat]
    tete, branche, utilisateur = struct.unpack_from(">III", k, 0)
    copie, type_racine = struct.unpack_from(">II", k, 12 + 40)
    racine = k[72:92]
    return {
        "cle_brute": k,
        "tete": tete,
        "branche": branche,
        "utilisateur": utilisateur,
        "copie": copie,
        "type_racine": type_racine,
        "racine": racine,
        "entrees": entrees,
        "hashinate": data[len(data) - 28 : len(data) - 8],
        "trie": [e["sha1"] for e in entrees] == sorted(e["sha1"] for e in entrees)
        and [e["sha1"] for e in par_offset] == [e["sha1"] for e in entrees],
    }


def ecrire_far4(far, octets_par_sha1, racine):
    """cwlib's build (SaveArchive.java:352-434) with hashinate=false: entries and FAT sorted by
    SHA-1, data in that order, zeros to 4 bytes, the key with its root hash replaced, the FAT,
    20 zero bytes, count, FAR4."""
    hs = sorted(octets_par_sha1)
    out = bytearray()
    fat = bytearray()
    for h in hs:
        fat += h + struct.pack(">II", len(out), len(octets_par_sha1[h]))
        out += octets_par_sha1[h]
    out += b"\0" * ((4 - len(out) % 4) % 4)
    k = bytearray(far["cle_brute"])
    k[72:92] = racine
    out += k + fat
    out += far["hashinate"] if far.get("garder_hashinate") else b"\0" * 20
    out += struct.pack(">I", len(hs)) + b"FAR4"
    return bytes(out)


# --- resource container, types/SerializedResource.java --------------------------------------------
def a_drapeaux(tete, bid, brev):
    # SerializedResource.java:145 (read) and :443 (write): flags byte from 0x297, or
    # Leerdammer >= LD_RESOURCES 2
    return tete >= 0x297 or (tete == LD_HEAD and bid == LD_ID and brev >= 2)


def lire_ressource(res):
    magie = res[:4]
    if len(res) < 12 or magie[3:4] not in (b"b", b"e"):
        raise ProfilError(f"not a binary resource: {magie!r}")
    tete, depoff = struct.unpack_from(">II", res, 4)
    if tete < 0x189:
        raise ProfilError(f"head {tete:#x} below 0x189 is not handled")
    p, bid, brev = 12, 0, 0
    if tete >= 0x271:
        bid, brev = struct.unpack_from(">HH", res, 12)
        p = 16
    drapeaux = 0
    if a_drapeaux(tete, bid, brev):
        drapeaux = res[p]
        p += 1
    compresse = res[p]
    p += 1
    taille_chiffree = None
    if magie[3:4] == b"e":
        taille_chiffree = struct.unpack_from(">I", res, p)[0]
        p += 4
        bourrage = (4 - taille_chiffree % 4) % 4
        if p + taille_chiffree + bourrage != depoff:
            raise ProfilError("encrypted block does not end at the dependency table")
        clair = xxtea(res[p:depoff], True)
        if any(clair[:bourrage]):
            raise ProfilError("XXTEA left padding is not zero: wrong key or not encrypted")
        flux = clair[bourrage:]
    else:
        flux = res[p:depoff]
    if not compresse:
        raise ProfilError("uncompressed payload not handled")
    donnees, morceaux = decompresser(flux)
    n = struct.unpack_from(">I", res, depoff)[0]
    q = depoff + 4
    deps = []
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
    if q != len(res):
        raise ProfilError(
            f"{len(res) - q} bytes after the dependency table (ALSR extra data?) not handled"
        )
    return {
        "magie": magie,
        "tete": tete,
        "bid": bid,
        "brev": brev,
        "drapeaux": drapeaux,
        "taille_chiffree": taille_chiffree,
        "flux": flux,
        "morceaux": morceaux,
        "donnees": donnees,
        "deps": deps,
    }


def decompresser(flux):
    if len(flux) < 4:
        raise ProfilError("chunk header missing")
    un, n = struct.unpack_from(">HH", flux, 0)
    if un != 1:
        raise ProfilError(f"chunk stream flag {un}, expected 1")
    p = 4 + 4 * n
    tailles = [struct.unpack_from(">HH", flux, 4 + 4 * i) for i in range(n)]
    out = bytearray()
    for c, d in tailles:
        bloc = flux[p : p + c]
        p += c
        if c == d:
            out += bloc
        else:
            z = zlib.decompressobj()
            plein = z.decompress(bloc)
            if len(plein) != d or not z.eof or z.unused_data:
                raise ProfilError("zlib chunk size mismatch")
            out += plein
    if p != len(flux):
        raise ProfilError(f"{len(flux) - p} bytes after the last chunk")
    return bytes(out), tailles


def compresser(donnees):
    """Compressor.getCompressedStream (util/Compressor.java:116-140) with the games' zlib settings.
    A chunk that does not shrink is stored as is (compressed size = plain size), which
    Compressor.decompressData accepts (:95-99). Whether the games store such chunks was not
    observed: every chunk in the lab files shrank."""
    blocs = [donnees[i : i + 0x8000] for i in range(0, len(donnees), 0x8000)]
    zs = []
    for b in blocs:
        c = zlib.compressobj(
            ZLIB_NIVEAU, zlib.DEFLATED, ZLIB_FENETRE, ZLIB_MEMOIRE, zlib.Z_DEFAULT_STRATEGY
        )
        z = c.compress(b) + c.flush()
        zs.append(z if len(z) < len(b) else b)
    out = bytearray(struct.pack(">HH", 1, len(blocs)))
    for b, z in zip(blocs, zs, strict=False):
        out += struct.pack(">HH", len(z), len(b))
    for z in zs:
        out += z
    return bytes(out)


def ecrire_ressource(r, flux):
    out = bytearray(r["magie"] + struct.pack(">II", r["tete"], 0))
    if r["tete"] >= 0x271:
        out += struct.pack(">HH", r["bid"], r["brev"])
    if a_drapeaux(r["tete"], r["bid"], r["brev"]):
        out.append(r["drapeaux"])
    out.append(1)
    if r["magie"][3:4] == b"e":
        # SerializedResource.java:465-468: unpadded size, then XXTEA
        out += struct.pack(">I", len(flux))
        out += xxtea(flux, False)
    else:
        out += flux
    struct.pack_into(">I", out, 8, len(out))
    out += struct.pack(">I", len(r["deps"]))
    for f, g, h, t in r["deps"]:
        out.append(f)
        if f & 2:
            out += struct.pack(">I", g)
        if f & 1:
            out += h
        out += struct.pack(">I", t)
    return bytes(out)


# --- revision -------------------------------------------------------------------------------------
class Rev:
    """types/data/Revision.java: version = head & 0xffff, subVersion = head >>> 16;
    has(LEERDAMMER, r) needs the full head 0x272 and branch id 0x4c44 (Revision.java is() and
    has())."""

    def __init__(self, tete, bid, brev, drapeaux):
        self.tete, self.bid, self.brev, self.drapeaux = tete, bid, brev, drapeaux
        self.v = tete & 0xFFFF
        self.sv = (tete >> 16) & 0xFFFF
        if self.sv:
            raise ProfilError("LBP3 profiles are not handled by this tool")
        if bid == 0x4431 and 0x3C1 <= self.v <= 0x3E2:
            raise ProfilError("Vita profiles are not handled by this tool")

    def ld(self, r):
        return self.tete == LD_HEAD and self.bid == LD_ID and self.brev >= r

    @property
    def leerdammer(self):
        return self.tete == LD_HEAD and self.bid == LD_ID


# --- primitive codec, io/streams/Memory{Input,Output}Stream.java ----------------------------------
class Lecteur:
    def __init__(self, data, rev):
        self.d, self.p, self.rev = data, 0, rev
        self.ci = bool(rev.drapeaux & 1)  # USE_COMPRESSED_INTEGERS
        self.cv = bool(rev.drapeaux & 2)  # USE_COMPRESSED_VECTORS
        self.cm = bool(rev.drapeaux & 4)  # USE_COMPRESSED_MATRICES
        self.vus = set()

    def raw(self, n):
        if n < 0 or self.p + n > len(self.d):
            raise ProfilError(f"read of {n} bytes past the end at {self.p}")
        b = self.d[self.p : self.p + n]
        self.p += n
        return b

    def leb(self):
        v, s = 0, 0
        while True:
            b = self.raw(1)[0]
            v |= (b & 0x7F) << s
            s += 7
            if not b & 0x80:
                return v
            if s > 70:
                raise ProfilError("LEB128 too long")

    def u32(self):
        return self.leb() if self.ci else struct.unpack(">I", self.raw(4))[0]

    def s32(self):
        if not self.ci:
            return struct.unpack(">i", self.raw(4))[0]
        v = self.leb()
        return (v >> 1) ^ -(v & 1)

    def u64(self):
        return self.leb() if self.ci else struct.unpack(">Q", self.raw(8))[0]

    def s64(self):
        if not self.ci:
            return struct.unpack(">q", self.raw(8))[0]
        v = self.leb()
        return (v >> 1) ^ -(v & 1)

    def f32(self):
        b = self.raw(4)
        x = struct.unpack(">f", b)[0]
        return f"nan:{b.hex()}" if math.isnan(x) else x

    def compte(self):
        n = self.u32()
        if n > len(self.d) - self.p:
            raise ProfilError(f"count {n} larger than the data left")
        return n


def _zz(v):
    return ((v << 1) ^ (v >> 63)) & M64


class Ecrivain:
    def __init__(self, rev):
        self.b, self.rev = bytearray(), rev
        self.ci, self.cv, self.cm = (
            bool(rev.drapeaux & 1),
            bool(rev.drapeaux & 2),
            bool(rev.drapeaux & 4),
        )

    def raw(self, b):
        self.b += b

    def leb(self, v):
        if v < 0:
            raise ProfilError("negative LEB128")
        while True:
            x = v & 0x7F
            v >>= 7
            self.b.append(x | (0x80 if v else 0))
            if not v:
                return

    def u32(self, v):
        if self.ci:
            self.leb(v)
        else:
            self.raw(struct.pack(">I", v & M32))

    def s32(self, v):
        if self.ci:
            self.leb(_zz(v))
        else:
            self.raw(struct.pack(">i", v))

    def u64(self, v):
        if self.ci:
            self.leb(v)
        else:
            self.raw(struct.pack(">Q", v & M64))

    def s64(self, v):
        if self.ci:
            self.leb(_zz(v))
        else:
            self.raw(struct.pack(">q", v))

    def f32(self, x):
        if isinstance(x, str):
            self.raw(bytes.fromhex(x[4:]))
        else:
            self.raw(struct.pack(">f", x))


def lire(r, kind):
    rev = r.rev
    if isinstance(kind, str):
        if kind == "u32":
            return r.u32()
        if kind == "s32":
            return r.s32()
        if kind == "u64":
            return r.u64()
        if kind == "s64":
            return r.s64()
        if kind in ("bool", "u8", "i8"):
            return r.raw(1)[0]
        if kind == "i16":
            return struct.unpack(">h", r.raw(2))[0]
        if kind == "i32f":
            return struct.unpack(">I", r.raw(4))[0]
        if kind == "s64f":
            return struct.unpack(">q", r.raw(8))[0]
        if kind == "f32":
            return r.f32()
        if kind == "v4":
            return [r.f32() for _ in range(4)]
        if kind == "sha1":
            return r.raw(20).hex()
        if kind == "wstr":
            n = r.s32()
            return r.raw(2 * n).decode("utf-16-be", "surrogatepass")
        if kind == "str":
            n = r.s32()
            return r.raw(n).decode("latin-1")
        if kind in ("intarray", "intarray_s"):
            n = r.compte()
            return [r.s32() if kind == "intarray_s" else r.u32() for _ in range(n)]
        if kind in ("intvector", "intvector_s"):
            if not r.cv:  # Serializer.java:1066-1069
                n = r.compte()
                return [r.s32() if kind == "intvector_s" else r.u32() for _ in range(n)]
            n = r.compte()
            if n == 0:
                return {"w": None, "v": []}
            w = r.raw(1)[0]
            vals = [0] * n
            for i in range(w):
                plan = r.raw(n)
                for j in range(n):
                    vals[j] |= plan[j] << (8 * i)
            return {"w": w, "v": vals}
        if kind == "longarray":
            return [r.u64() for _ in range(r.compte())]
        if kind == "floatarray":
            return [r.f32() for _ in range(r.compte())]
        if kind == "bytearray":
            return r.raw(r.compte()).hex()
        if kind == "desc":
            return lire_desc(r)
        if (
            kind == "res"
        ):  # resource() with isDescriptor false: flags first above 0x22e (Serializer.java:875-905)
            rf = r.u32() if rev.v > 0x22E else None
            return {"rf": rf, "d": lire_desc(r)}
        if kind == "m44":
            masque = struct.unpack(">H", r.raw(2))[0] if r.cm else 0xFFFF
            return {
                "m": masque if r.cm else None,
                "f": [r.f32() for i in range(16) if masque & (1 << i)],
            }
        raise ProfilError(f"unknown kind {kind}")
    t = kind[0]
    if t == "bytes":
        return r.raw(kind[1]).hex()
    if t == "struct":
        return lire_struct(r, kind[1])
    if t == "array":
        return [lire_struct(r, kind[1]) for _ in range(r.compte())]
    if t == "arrayref":
        return [lire_ref(r, kind[1]) for _ in range(r.compte())]
    if t == "ref":
        return lire_ref(r, kind[1])
    if t == "list":
        return [lire(r, kind[1]) for _ in range(r.compte())]
    if t == "pair":
        return [lire(r, kind[1]), lire(r, kind[2])]
    raise ProfilError(f"unknown kind {kind}")


def lire_desc(r):
    """Serializer.resource(..., isDescriptor=true): one flag byte, the GUID (u32) then the SHA-1;
    HASH and GUID bits swap below version 0x191 (Serializer.java:875-919). The raw flag is kept."""
    hb, gb = (2, 1) if r.rev.v < 0x191 else (1, 2)
    f = r.raw(1)[0]
    if f == 0:
        return None
    d = {"f": f}
    if f & gb:
        d["guid"] = r.u32()
    if f & hb:
        d["sha1"] = r.raw(20).hex()
    return d


def lire_ref(r, nom):
    """Serializer.reference (Serializer.java:1208-1255): i32 id, 0 = null; a known id is a
    back-reference."""
    i = r.u32()
    if i == 0:
        return None
    if i in r.vus:
        return {"ref": i}
    r.vus.add(i)
    return {"ref": i, "v": lire_struct(r, nom)}


def lire_struct(r, nom):
    out = {}
    for champ, kind in SCHEMAS[nom](r.rev):
        out[champ] = lire(r, kind)
    return out


def ecrire(w, kind, x):
    rev = w.rev
    if isinstance(kind, str):
        if kind == "u32":
            return w.u32(x)
        if kind == "s32":
            return w.s32(x)
        if kind == "u64":
            return w.u64(x)
        if kind == "s64":
            return w.s64(x)
        if kind in ("bool", "u8", "i8"):
            return w.raw(bytes([x]))
        if kind == "i16":
            return w.raw(struct.pack(">h", x))
        if kind == "i32f":
            return w.raw(struct.pack(">I", x))
        if kind == "s64f":
            return w.raw(struct.pack(">q", x))
        if kind == "f32":
            return w.f32(x)
        if kind == "v4":
            for f in x:
                w.f32(f)
            return None
        if kind == "sha1":
            return w.raw(bytes.fromhex(x))
        if kind == "wstr":
            b = x.encode("utf-16-be", "surrogatepass")
            w.s32(len(b) // 2)
            return w.raw(b)
        if kind == "str":
            b = x.encode("latin-1")
            w.s32(len(b))
            return w.raw(b)
        if kind in ("intarray", "intarray_s"):
            w.u32(len(x))
            for v in x:
                w.s32(v) if kind == "intarray_s" else w.u32(v)
            return None
        if kind in ("intvector", "intvector_s"):
            if not w.cv:
                return ecrire(w, "intarray_s" if kind == "intvector_s" else "intarray", x)
            w.u32(len(x["v"]))
            if not x["v"]:
                return None
            w.raw(bytes([x["w"]]))
            for i in range(x["w"]):
                w.raw(bytes((v >> (8 * i)) & 0xFF for v in x["v"]))
            return None
        if kind == "longarray":
            w.u32(len(x))
            for v in x:
                w.u64(v)
            return None
        if kind == "floatarray":
            w.u32(len(x))
            for v in x:
                w.f32(v)
            return None
        if kind == "bytearray":
            b = bytes.fromhex(x)
            w.u32(len(b))
            return w.raw(b)
        if kind == "desc":
            return ecrire_desc(w, x)
        if kind == "res":
            if rev.v > 0x22E:
                w.u32(x["rf"])
            return ecrire_desc(w, x["d"])
        if kind == "m44":
            if w.cm:
                w.raw(struct.pack(">H", x["m"]))
            for f in x["f"]:
                w.f32(f)
            return None
        raise ProfilError(f"unknown kind {kind}")
    t = kind[0]
    if t == "bytes":
        return w.raw(bytes.fromhex(x))
    if t == "struct":
        return ecrire_struct(w, kind[1], x)
    if t in ("array", "arrayref", "list"):
        w.u32(len(x))
        for e in x:
            if t == "array":
                ecrire_struct(w, kind[1], e)
            elif t == "arrayref":
                ecrire_ref(w, kind[1], e)
            else:
                ecrire(w, kind[1], e)
        return None
    if t == "ref":
        return ecrire_ref(w, kind[1], x)
    if t == "pair":
        ecrire(w, kind[1], x[0])
        return ecrire(w, kind[2], x[1])
    raise ProfilError(f"unknown kind {kind}")


def ecrire_desc(w, d):
    hb, gb = (2, 1) if w.rev.v < 0x191 else (1, 2)
    if d is None:
        return w.raw(b"\0")
    w.raw(bytes([d["f"]]))
    if d["f"] & gb:
        w.u32(d["guid"])
    if d["f"] & hb:
        w.raw(bytes.fromhex(d["sha1"]))
    return None


def ecrire_ref(w, nom, x):
    if x is None:
        return w.u32(0)
    w.u32(x["ref"])
    if "v" in x:
        ecrire_struct(w, nom, x["v"])
    return None


def ecrire_struct(w, nom, x):
    for champ, kind in SCHEMAS[nom](w.rev):
        ecrire(w, kind, x[champ])


# --- schemas: one function per cwlib class, in the order of its serialize() -----------------------
def s_local_profile(c):
    """resources/RLocalProfile.java:380-883, LBP1/LBP2 part (subVersion 0)."""
    v = c.v
    f = []
    if v < 0x187:  # :387-391
        raise ProfilError("RLocalProfile below 0x187 is not read by cwlib")
    f += [
        ("inventory", ("array", "InventoryItem")),
        ("stringTable", ("struct", "StringLookupTable")),
    ]  # :393-394
    if v >= 0x3B6:
        f.append(("fromProductionBuild", "bool"))  # :396-397
    if (
        0x133 <= v < 0x1DF or 0x128 < v < 0x269
    ):  # :399-407 are empty in cwlib: these revisions are not readable
        raise ProfilError("cwlib does not describe this revision's SlotID[] / LockStates fields")
    if v > 0x1E3:
        f.append(("lbp1TutorialStates", ("list", ("pair", "u32", "u32"))))  # :409-433
    if v > 0x265:
        f += [("dlcPackViewed", "intarray_s"), ("dlcPackShown", "intarray_s")]  # :435-439
    if v > 0x1E4:
        f.append(("lbp1MainMenuButtonUnlocks", "u32"))  # :441-442
    if v >= 0x16E:
        f.append(("playedLevelData", ("array", "PlayedLevelData")))  # :444-446
    if v > 0x379:
        f += [
            ("viewedLevelData", ("array", "ViewedLevelData")),
            ("viewedPlayerData", ("array", "ViewedPlayerData")),
        ]
    if v > 0x16D:
        f.append(("oldMyMoonSlots", ("list", ("struct", "MoonEntry"))))  # :460-481
    if v > 0x20D:
        f.append(("copiedFromAnotherUser", "bool"))
    if v > 0x267:
        f.append(("fixedUpByDeveloper", "bool"))
    if v > 0x296 or c.ld(0x3):  # LD_SAVEGAME_INFO
        f += [("showSaveGameInfo", "bool"), ("totalLevelCount", "u32")]
    if v > 0x393:
        f.append(("lastMmPicksCount", "u32"))
    if v > 0x2CB or c.ld(0xD):  # LD_NEWS_TIMESTAMP
        f.append(("lastNewsItemTimestamp", "s64"))
    if v > 0x323:
        f.append(("lastStreamEventTimestamp", "s64"))
    if v > 0x2CC or c.ld(0x12):  # LD_QUEUE
        f.append(("lolcatFtwTimestamp", "s64"))
    if v >= 0x328:
        f.append(("oldTextSearches", ("list", "wstr")))  # :505-512
    f += [
        ("oldDiscoveredLinks", ("array", "SlotLink")),
        ("pendingLinks", ("array", "SlotLink")),
        ("lastPlayed", ("struct", "SlotID")),
    ]  # :514-517
    if v > 0x17D:
        f.append(("lbp1VideosPlayed", "intarray"))
    if v > 0x36B:
        f.append(("lbp2VideosPlayed", "intarray"))
    if v > 0x16F:
        f.append(("currentPlayerMetrics", ("struct", "PlayerMetrics")))
    if v > 0x1AB:
        f.append(("lastPostedPlayerMetrics", ("struct", "PlayerMetrics")))
    if v > 0x1B8:
        f.append(("lbp1GameProgressionStatus", "u32"))  # :539-541, enum32 GameProgressionStatus
    if v > 0x1CF:
        f += [
            ("lbp1GameProgressionEventHappenedBits", "u32"),
            ("lbp1GameProgressionEventsExplainedBits", "u32"),
        ]
    if v > 0x26C:
        f.append(("demoProgressionStatus", "u32"))
    if v > 0x36B:
        f.append(("lbp2GameProgressionFlags", "u32"))  # :554-555
    if v >= 0x387:
        f.append(("pendingInventoryItems", ("array", "InventoryItem")))
    f.append(("podLevel", "desc"))  # :561
    if v > 0x14F:
        f.append(("playerId", ("struct", "NetworkPlayerID")))
    if v > 0x296 or c.ld(0x3):
        f += [
            ("ownerPlayerId", ("struct", "NetworkPlayerID")),
            ("ownerPsid", ("struct", "OpenPSID")),
        ]
    if v > 0x2EB or c.ld(0x16):  # LD_OWNER_ID
        f.append(("ownerUserId", "u32"))
    if v > 0x175:
        f.append(("eulaAgreed", "sha1"))  # :575-576
    if v >= 0x3D5:
        f.append(("acceptingPlayer", ("struct", "NetworkPlayerID")))
    f.append(("syncedProfile", "desc"))
    if v > 0x1A1:
        f += [
            ("voipMutedPlayers", ("array", "NetworkPlayerID")),
            ("voipChatPaused", "bool"),
            ("enableMusicInPlayMode", "bool"),
        ]
    if v > 0x1B4:
        f.append(("enableMusicInPod", "bool"))
    if v > 0x1B5:
        f += [
            ("legacyInventoryCollections", ("arrayref", "LegacyInventoryCollection")),
            ("legacyInventoryViews", ("arrayref", "InventoryView")),
        ]
    if v > 0x316:
        f.append(("inventoryCollections", ("arrayref", "InventoryCollection")))
    if v > 0x1E0:
        f.append(("avatarIcon", "desc"))
    if v > 0x23C:
        f.append(("saveIcon", "desc"))
    if v > 0x1E5:
        f.append(("lbp1CreateModeVOProgress", "u32"))
    if v > 0x1FF:
        f += [("gamma", "f32"), ("screenSize", "f32")]
    if v > 0x35E:
        f.append(("hasSeenCalibrationScreen", "bool"))
    if v > 0x205:
        f.append(("lbp1VOPlayed", "intvector_s"))
    if v > 0x36B:
        f.append(("lbp2VOPlayed", "intvector_s"))
    if v > 0x23A:
        f.append(("subtitleMode", "s32"))
    if 0x255 < v < 0x351:
        f.append(("unknown_0x256_0x350", "u32"))  # :636-639, cwlib writes 0
    if v > 0x32E:
        f.append(("pinsAwarded", ("struct", "PinsAwarded")))
    if v > 0x260:
        f.append(("userSettingPhotoBooth", "bool"))
        f.append(
            ("userSettingCollection", "bool")
        )  # subVersion 0: no userSettingAdvancedEditMode (:650)
        if v == 0x261:
            f.append(("unknown_0x261", "bool"))
    if v > 0x2D2 or c.ld(0x14):  # LD_THERMOMETER
        f.append(("showThermometer", "bool"))
    if v > 0x383:
        f.append(("saveOnlinePlaySettings", "bool"))
    if v > 0x30D:
        f += [
            ("onlinePlayMode", "u32"),
            ("friendJoinRequestMode", "u32"),
            ("nonFriendJoinRequestMode", "u32"),
        ]
    if v > 0x352:
        f += [("lbp2TutorialsPlayed", "intarray"), ("sectionHeadingToggled", "intvector")]
    if v > 0x366:
        f.append(("lastLegacyImportedProfileHashLBP1", ("list", "sha1")))
    if v > 0x36B:
        f.append(("playedLBP1", "bool"))
    if v > 0x3AE:
        f.append(("lbp2TutorialUnlockButtonUnleashed", "bool"))  # :712-714
    if v >= 0x28C:
        f.append(("hiddenCategories", "intvector"))
    if v >= 0x2D2:
        f.append(("collectedBubbles", ("array", "CollectedBubble")))
    if v > 0x2F5 or c.ld(0x17):  # LD_WATER_LEVELS
        f.append(("numWaterLevelsPlayed", "u32"))
    if v > 0x3CF:
        f.append(("autoFilterOn", "bool"))
    if v > 0x3D2:
        f += [("hasUsed6Axis", "bool"), ("hasUsedMove", "bool")]
    if v > 0x3DB:
        f.append(("paintProperties", ("struct", "PaintProperties")))
    if v > 0x3E2:
        f.append(("distanceMovedWhilstAttracted", "f32"))
    if v > 0x3E4:
        f += [("beakersUsedPart1", "s32"), ("beakersUsedPart2", "s32")]
    if v > 0x3EB:
        f.append(("profileFlags", "u32"))
    if v > 0x3EE:
        f.append(("playerDataLabels", ("struct", "PlayerDataLabels")))
    if v > 0x3F1:
        f += [("goldMedalsAwarded", "intvector"), ("goldMedalStoryArcPins", "i8")]
    if v > 0x3F2:
        f += [
            ("twitterEnabled", "bool"),
            ("facebookEnabled", "bool"),
            ("twitterAccessToken", "str"),
            ("twitterAccessTokenSecret", "str"),
        ]
    if v > 0x3F3:
        f.append(("playedLBP2", "bool"))
    if v > 0x3F4:
        f += [("createChallengeTutorialSeen", "bool"), ("playChallengeTutorialSeen", "bool")]
    if 0x3F5 < v < 0x3F9:
        f.append(("lastLegacyImportedProfileHashLBP2", ("list", "sha1")))  # :821-829
    if v > 0x3F7:
        f.append(("ownedLBP", "u32"))
    return f


def s_inventory_item(c):
    """structs/profile/InventoryItem.java:82-118 (subVersion 0: no tempGUID)."""
    if c.v < 0x235:
        raise ProfilError("InventoryItem below r565 is not supported by cwlib")
    f = [("plan", "desc"), ("details", ("struct", "InventoryItemDetails")), ("UID", "i32f")]
    if c.v < 0x36C:
        f += [("tutorialLevel", "i32f"), ("tutorialVideo", "i32f")]
    f.append(("flags", "i32f"))
    if c.v >= 0x34A:
        f.append(("userCategoryIndex", "i32f"))
    return f


def s_inventory_item_details(c):
    """structs/inventory/InventoryItemDetails.java:146-377."""
    v = c.v
    if v > 0x37C:  # :154-200
        return [
            ("dateAdded", "s64"),
            ("levelUnlockSlotID", ("struct", "SlotID")),
            ("highlightSound", "u32"),
            ("colour", "u32"),
            ("type", "u32"),
            ("subType", "u32"),
            ("titleKey", "u32"),
            ("descriptionKey", "u32"),
            ("creationHistory", ("ref", "CreationHistory")),
            ("icon", "desc"),
            ("userCreatedDetails", ("ref", "UserCreatedDetails")),
            ("photoData", ("ref", "InventoryItemPhotoData")),
            ("eyetoyData", ("ref", "EyetoyData")),
            ("locationIndex", "i16"),
            ("categoryIndex", "i16"),
            ("primaryIndex", "i16"),
            ("creator", ("ref", "NetworkPlayerID")),
            ("toolType", "i8"),
            ("flags", "i8"),
        ]
    if v < 0x233:
        raise ProfilError("InventoryItemDetails below 0x233 not handled")
    f = [
        ("highlightSound", "i32f"),
        ("levelUnlockSlotType", "i32f"),
        ("levelUnlockSlotNumber", "i32f"),
        ("locationIndex", "i32f"),
        ("categoryIndex", "i32f"),
        ("primaryIndex", "i32f"),
        ("lastUsed", "i32f"),
        ("numUses", "i32f"),
    ]  # :304-323
    if v > 0x234:
        f.append(("pad", "i32f"))
    f += [
        ("dateAdded", "s64f"),
        ("fluffCost", "i32f"),
        ("colour", "i32f"),
        ("type", "i32f"),
        ("subType", "i32f"),
        ("toolType", "i32f"),
        ("creator", ("struct", "NetworkPlayerID")),
        ("allowEmit", "bool"),
        ("shareable", "bool"),
        ("copyright", "bool"),
    ]
    if v > 0x334:
        f.append(("flags", "i8"))
    if c.ld(0x8) or v > 0x2BA:  # LD_LAMS_KEYS
        f += [("titleKey", "u32"), ("descriptionKey", "u32")]
    else:
        f.append(("translationTag", "str"))
    f += [
        ("userCreatedDetails", ("struct", "UserCreatedDetails")),
        ("creationHistory", ("struct", "CreationHistory")),
        ("icon", "desc"),
        ("photoData", ("ref", "InventoryItemPhotoData")),
        ("eyetoyData", ("ref", "EyetoyData")),
    ]
    if v > 0x358:
        f.append(("unknown_u8", "u8"))
    return f


def s_creation_history(c):
    # structs/inventory/CreationHistory.java:35-61: count, then fixed 20-byte strings above
    # 0x37c, else wstr
    return [("creators", ("list", ("bytes", 0x14) if c.v > 0x37C else "wstr"))]


def s_photo_data(c):
    f = [("icon", "desc"), ("sticker", "desc"), ("photoMetadata", ("struct", "PhotoMetadata"))]
    if c.v > 0x3C7:
        f.append(("painting", "desc"))
    return f


def s_eyetoy(c):
    if c.v < 0x15E:
        return []
    f = [
        ("frame", "res"),
        ("alphaMask", "res"),
        ("colorCorrection", "m44"),
        ("colorCorrectionSrc", ("struct", "ColorCorrection")),
    ]
    if c.v > 0x39F:
        f.append(("outline", "res"))
    return f


def s_network_online_id(c):
    # types/data/NetworkOnlineID.java:32-43
    p = c.v < 0x234
    return (
        ([("pre16", "u32")] if p else [])
        + [("data", ("bytes", 16)), ("term", "i8")]
        + ([("pre3", "u32")] if p else [])
        + [("dummy", ("bytes", 3))]
    )


def s_network_player_id(c):
    # types/data/NetworkPlayerID.java:33-44
    p = c.v < 0x234
    return (
        [("handle", ("struct", "NetworkOnlineID"))]
        + ([("pre8a", "u32")] if p else [])
        + [("opt", ("bytes", 8))]
        + ([("pre8b", "u32")] if p else [])
        + [("reserved", ("bytes", 8))]
    )


def s_played_level_data(c):
    """structs/profile/PlayedLevelData.java:63-135."""
    v = c.v
    f = [("slotID", ("struct", "SlotID"))]
    if v > 0x1FD:
        f.append(("lastPlayedTimestamp", "s64"))
    if v > 0x200:
        f.append(("localHighScore", "intarray"))
    if 0x268 < v < 0x399:
        f += [("discovered", "bool"), ("unlocked", "bool")]  # :76-80, cwlib writes false
    if v < 0x269:
        f += [("playCount", "u32"), ("completionCount", "u32"), ("acedCount", "u32")]
    else:
        f += [("playCount", "i16"), ("completionCount", "i16"), ("acedCount", "i16")]
    if v > 0x1C1:
        f.append(("collectables", ("array", "CollectableData")))
    if v > 0x1E3:
        f.append(("videos", "intarray"))
    if v > 0x363:
        f += [("linkedLevels", ("array", "SlotID")), ("subLevels", ("array", "SlotID"))]
    if v > 0x265:
        f.append(("levelHash", "sha1"))
    if 0x265 < v < 0x399:
        f.append(("levelHasDLC", "bool"))  # :110-111, cwlib writes false
    if v > 0x398:
        f.append(("flags", "i16"))
    return f


def s_player_metrics(c):
    """structs/profile/PlayerMetrics.java:56-132."""
    v = c.v
    f = []
    if v > 0x16F:
        f += [
            ("totalTime", "u32"),
            ("editingTime", "u32"),
            ("playingTime", "u32"),
            ("idlingTime", "u32"),
        ]
    if v > 0x183:
        f.append(("multiplayerGamesCount", "u32"))
    if v > 0x1C9:
        f.append(("playLadderPoints", "f32"))
    if v > 0x1AB:
        f.append(("storyLevelCompletionCount", "u32"))
    if v > 0x1F7:
        f.append(("communityLevelCompletionCount", "u32"))
    if v > 0x1AB:
        f.append(("levelCompletionCount", "u32"))
    if v > 0x1F7:
        f.append(("levelsTaggedCount", "u32"))
    if v > 0x1C9:
        f.append(("gamesWithRandomPlayersCount", "u32"))
    if 0x1DE < v < 0x2CB and (not c.leerdammer or c.brev < 0x11):  # LD_REMOVED_ENEMY_STAT
        f.append(("enemiesKilled", "u32"))
    if v > 0x1DE:
        f.append(("pointsCollected", "f32"))
    if v >= 0x1EA:
        f.append(("stats", "longarray"))
    return f


def s_pins_awarded(c):
    """structs/profile/PinsAwarded.java:37-65 (PROFILE_PINS 0x385, PIN_FLAGS 0x33b, WEEKDAYS
    0x34b)."""
    f = []
    if c.v >= 0x385:
        f += [
            ("pinAwards", ("array", "PinAward")),
            ("pinProgress", ("array", "PinProgress")),
            ("recentlyAwardedPinIDs", "intvector"),
            ("profileDisplayPinIDs", "intvector"),
        ]
    if c.v >= 0x33B:
        f.append(("pinsFlags", "i8"))
    if c.v >= 0x34B:
        f.append(("weekdaysPlayedBits", "i8"))
    return f


def s_slot(c):
    """structs/slot/Slot.java:167-326, subVersion 0 and not Vita (ADVENTURE 0x145 is a
    subVersion)."""
    v = c.v
    f = [
        ("id", ("struct", "SlotID")),
        ("root", "desc"),
        ("icon", "desc"),
        ("location", "v4"),
        ("authorID", ("struct", "NetworkOnlineID")),
    ]
    if v >= 0x13B:
        f.append(("authorName", "wstr"))
    if v >= 0x183:
        f.append(("translationTag", "str"))
    f += [("name", "wstr"), ("description", "wstr"), ("primaryLinkLevel", ("struct", "SlotID"))]
    if v >= 0x134:
        f.append(("group", ("struct", "SlotID")))
    f.append(("initiallyLocked", "bool"))
    if v > 0x237:
        f += [("shareable", "bool"), ("backgroundGUID", "u32")]
    if v >= 0x333:
        f.append(("planetDecorations", "desc"))
    if v < 0x188:
        f.append(("unknown_188", "u8"))
    f.append(("developerLevelType", "u32") if v > 0x1DE else ("sideMission", "bool"))
    if 0x1AD < v < 0x1B9:
        f.append(("unknown_1ad", "u8"))
    if 0x1B8 < v < 0x36C:
        f.append(("gameProgressionState", "u32"))
    if v <= 0x2C3:
        return f
    if v >= 0x33C:
        f.append(("labels", ("array", "Label")))
    if v >= 0x2EA:
        f.append(("collectabubblesRequired", ("array", "Collectabubble")))
    if v >= 0x2F4:
        f.append(("collectabubblesContained", ("array", "Collectabubble")))
    if v >= 0x352:
        f.append(("isSubLevel", "bool"))
    if v < 0x3D0:
        return f
    f += [("minPlayers", "i8"), ("maxPlayers", "i8"), ("moveRecommended", "bool")]
    if v >= 0x3E9:
        f.append(("crossCompatible", "bool"))
    if v >= 0x3D1:
        f.append(("showOnPlanet", "bool"))
    if v >= 0x3D2:
        f.append(("livesOverride", "i8"))
    return f


SCHEMAS = {
    "RLocalProfile": s_local_profile,
    "InventoryItem": s_inventory_item,
    "InventoryItemDetails": s_inventory_item_details,
    "UserCreatedDetails": lambda c: [("name", "wstr"), ("description", "wstr")],
    "CreationHistory": s_creation_history,
    "InventoryItemPhotoData": s_photo_data,
    "PhotoMetadata": lambda c: [
        ("photo", "desc"),
        ("level", ("struct", "SlotID")),
        ("levelName", "wstr"),
        ("levelHash", "sha1"),
        ("timestamp", "s64"),
        ("users", ("array", "PhotoUser")),
    ],
    "PhotoUser": lambda c: [("PSID", ("bytes", 0x14)), ("user", "wstr"), ("bounds", "v4")],
    "EyetoyData": s_eyetoy,
    "ColorCorrection": lambda c: [
        (n, "f32")
        for n in ("saturation", "hueShift", "brightness", "contrast", "tintHue", "tintAmount")
    ],
    "NetworkOnlineID": s_network_online_id,
    "NetworkPlayerID": s_network_player_id,
    "OpenPSID": lambda c: [("high", "u64"), ("low", "u64")],
    "SlotID": lambda c: [("slotType", "u32"), ("slotNumber", "u32")],
    "StringLookupTable": lambda c: [
        ("unsorted", "bool"),
        ("sortEnabled", "bool"),
        ("rawIndexToSortedIndex", "intvector"),
        ("stringList", ("array", "SortString")),
    ],
    "SortString": lambda c: [("lamsKeyID", "u32"), ("string", "wstr"), ("index", "u32")],
    "PlayedLevelData": s_played_level_data,
    "CollectableData": lambda c: [("plan", "desc"), ("source", "s32")] if c.v >= 0x1C2 else [],
    "ViewedLevelData": lambda c: (
        [("slotID", ("struct", "SlotID"))]
        + [
            (n, "s32")
            for n in (
                "lastReviewCount",
                "lastCommentCount",
                "lastPhotoCount",
                "lastAuthorPhotoCount",
            )
        ]
        + [("lastStreamEventTimestamp", "s64"), ("lastViewedTimestamp", "s64")]
    ),
    "ViewedPlayerData": lambda c: (
        [("onlineID", ("struct", "NetworkOnlineID"))]
        + [
            (n, "s32")
            for n in (
                "lastReviewCount",
                "lastCommentCount",
                "lastPhotosByMeCount",
                "lastPhotosWithMeCount",
                "lastFavouriteSlotsCount",
                "lastFavouriteUsersCount",
            )
        ]
        + [("lastStreamEventTimestamp", "s64"), ("lastViewedTimestamp", "s64")]
    ),
    "SlotLink": lambda c: [("from", ("struct", "SlotID")), ("to", ("struct", "SlotID"))],
    "PlayerMetrics": s_player_metrics,
    "LegacyInventoryCollection": lambda c: [
        ("inventoryViews", ("arrayref", "InventoryView")),
        ("currentPageNumber", "u32"),
        ("collectionID", "u32"),
        ("actionOnItemSelect", "u32"),
    ],
    "InventoryView": lambda c: [
        ("type", "u32"),
        ("subType", "u32"),
        ("title", "wstr"),
        ("heartedOnly", "bool"),
        ("customID", "u32"),
        ("currentSortMode", "u32"),
        ("desiredSortMode", "u32"),
    ],
    "InventoryCollection": lambda c: [
        ("inventoryCollectionIndex", "u32"),
        ("inventoryPageInstances", ("arrayref", "InventoryPage")),
        ("currentPageNumber", "u32"),
    ],
    "InventoryPage": lambda c: [("inventoryPageTitleKey", "u32"), ("desiredSortMode", "u32")],
    "PinsAwarded": s_pins_awarded,
    "PinAward": lambda c: [("pinID", "u32"), ("awardCount", "u32")],
    "PinProgress": lambda c: [("progressType", "u32"), ("progressCount", "u32")],
    "CollectedBubble": lambda c: [("level", "desc"), ("thingUID", "u32"), ("plan", "desc")],
    "PaintProperties": lambda c: (
        [
            ("triggerOverride", "u32"),
            ("stickerSaveSize", "u32"),
            ("angleOverride", "bool"),
            ("uiHidden", "bool"),
            ("lastAutoSave", "desc"),
        ]
        + ([("useDefaultBackground", "bool")] if c.v >= 0x3E0 else [])
    ),
    "PlayerDataLabels": lambda c: (
        [("values", ("array", "DataLabelValue"))]
        + ([("protectedIds", ("array", "NetworkOnlineID"))] if c.v >= 0x3EF else [])
    ),
    "DataLabelValue": lambda c: (
        [("creatorID", ("struct", "NetworkOnlineID")), ("labelIndex", "u32")]
        + ([("analogue", "floatarray"), ("ternary", "bytearray")] if c.v >= 0x3EF else [])
    ),
    "Slot": s_slot,
    "MoonEntry": lambda c: [("key", ("struct", "SlotID")), ("slot", ("struct", "Slot"))],
    "Label": lambda c: [("key", "u32"), ("order", "u32")],
    "Collectabubble": lambda c: [("plan", "desc"), ("count", "u32")],
}


# --- whole file -----------------------------------------------------------------------------------
def analyser_octets(data):
    far = lire_far4(data)
    par_sha1 = {e["sha1"]: e["octets"] for e in far["entrees"]}
    if far["type_racine"] != 32:
        raise ProfilError(f"root type {far['type_racine']}, expected 32 (LOCAL_PROFILE)")
    brut = par_sha1.get(far["racine"])
    if brut is None:
        raise ProfilError("root entry missing")
    if hashlib.sha1(brut, usedforsecurity=False).digest() != far["racine"]:
        raise ProfilError("root entry does not match its SHA-1")
    res = lire_ressource(brut)
    if res["magie"][:3] != b"IPR":
        raise ProfilError(f"root resource is {res['magie']!r}, expected IPR")
    rev = Rev(res["tete"], res["bid"], res["brev"], res["drapeaux"])
    r = Lecteur(res["donnees"], rev)
    profil = lire_struct(r, "RLocalProfile")
    if r.p != len(res["donnees"]):
        raise ProfilError(f"profile parse ended at {r.p} of {len(res['donnees'])} bytes")
    return {"far": far, "par_sha1": par_sha1, "res": res, "rev": rev, "profil": profil}


def positions(a):
    """Start and end offset, in the plain profile data, of every top-level RLocalProfile field."""
    r = Lecteur(a["res"]["donnees"], a["rev"])
    out = {}
    for champ, kind in s_local_profile(a["rev"]):
        debut = r.p
        lire(r, kind)
        out[champ] = (debut, r.p)
    return out


def analyser(chemin):
    return analyser_octets(Path(chemin).read_bytes())


def serialiser_profil(a, profil=None):
    w = Ecrivain(a["rev"])
    ecrire_struct(w, "RLocalProfile", a["profil"] if profil is None else profil)
    return bytes(w.b)


def reconstruire(a, profil=None):
    """The littlefart bytes for profil (default: the parsed one): serialize, compress, encrypt,
    archive."""
    donnees = serialiser_profil(a, profil)
    racine = ecrire_ressource(a["res"], compresser(donnees))
    h = hashlib.sha1(racine, usedforsecurity=False).digest()
    entrees = {k: v for k, v in a["par_sha1"].items() if k != a["far"]["racine"]}
    entrees[h] = racine
    return ecrire_far4(a["far"], entrees, h)


def aller_retour(chemin):
    data = Path(chemin).read_bytes()
    a = analyser_octets(data)
    res = a["res"]
    donnees = serialiser_profil(a)
    flux = compresser(res["donnees"])
    conteneur = ecrire_ressource(res, res["flux"])
    fichier = reconstruire(a)
    premier = next((i for i, (x, y) in enumerate(zip(fichier, data, strict=False)) if x != y), None)
    return {
        "fichier": str(chemin),
        "octets": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "tete": hex(res["tete"]),
        "branche": f"{res['bid']:#06x}:{res['brev']:#x}",
        "drapeaux": res["drapeaux"],
        "entrees_far4": len(a["far"]["entrees"]),
        "far4_trie": a["far"]["trie"],
        "hashinate_zero": a["far"]["hashinate"] == b"\0" * 20,
        "octets_profil": len(res["donnees"]),
        "morceaux_zlib": len(res["morceaux"]),
        "profil_identique": donnees == res["donnees"],
        "zlib_identique": flux == res["flux"],
        "conteneur_identique": conteneur == a["par_sha1"][a["far"]["racine"]],
        "fichier_identique": fichier == data,
        "premier_ecart_fichier": premier,
    }


def aplatir(x, prefixe=""):
    """Flatten a parsed value into path -> scalar, for diffs."""
    out = {}
    if isinstance(x, dict):
        for k, v in x.items():
            out.update(aplatir(v, f"{prefixe}.{k}" if prefixe else k))
    elif isinstance(x, list):
        out[prefixe + "#"] = len(x)
        for i, v in enumerate(x):
            out.update(aplatir(v, f"{prefixe}[{i}]"))
    else:
        out[prefixe] = x
    return out


def ecart(a, b):
    fa, fb = aplatir(a["profil"]), aplatir(b["profil"])
    return {k: [fa.get(k), fb.get(k)] for k in sorted(set(fa) | set(fb)) if fa.get(k) != fb.get(k)}


def poser(a, valeurs):
    """Les champs entiers de premier niveau mis aux valeurs données, dans une copie du profil.

    Refuse un champ inconnu ou qui n'est pas un entier, et une valeur que
    l'encodage du champ ne tient pas.
    """
    p = json.loads(json.dumps(a["profil"]))
    kinds = dict(s_local_profile(a["rev"]))
    for nom, x in valeurs.items():
        if nom not in p:
            raise ProfilError(f"champ inconnu: {nom}")
        if not isinstance(p[nom], int) or isinstance(p[nom], bool):
            raise ProfilError(f"{nom} n'est pas un champ entier")
        k = kinds[nom]
        if k in ("bool", "u8", "i8") and not 0 <= x <= 255:
            raise ProfilError(f"{nom} tient sur un octet")
        if k == "u32" and not 0 <= x <= M32:
            raise ProfilError(f"{nom} est un entier non signé de 32 bits")
        p[nom] = x
    return p


def jamais_connecte(a):
    """Vrai si le profil n'a jamais été connecté : l'EULA du serveur non acceptée, aucun NPID.

    Au labo, les profils passés en ligne portent `eulaAgreed` non nul et le nom en
    ligne dans `playerId` (« essai-a ») ; ceux joués hors ligne, des zéros.
    """
    p = a["profil"]
    eula = p.get("eulaAgreed")
    joueur = (p.get("playerId") or {}).get("handle") or {}
    donnees = joueur.get("data", "")
    return (eula is None or set(eula) <= {"0"}) and set(donnees) <= {"0"}
