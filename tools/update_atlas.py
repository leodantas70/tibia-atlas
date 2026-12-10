#!/usr/bin/env python3
"""Atualiza o HTML do Tibia Atlas a partir de Assets e complementos confirmados.

O HTML atual contém o resultado dos decodificadores binários da v1.1. Este
sincronizador aplica as regras editoriais, registra hashes de todos os Assets e
mescla dados que não existem nos arquivos do cliente (peso, proteções, baús e
preços de comércio confirmados).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import re
import struct
import zlib
from pathlib import Path


DATA_RE = re.compile(
    r'(<script id="data" type="application/json">)(.*?)(</script>)', re.S
)


def is_corpse(name: str) -> bool:
    value = " ".join(name.lower().split())
    return bool(
        re.match(r"^(?:a |an )?(?:dead|slain)\b", value)
        or re.match(r"^(?:the )?remains of\b", value)
        or re.match(r"^(?:a |an )?corpse\b", value)
    )


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def load_item_stats(path: Path) -> tuple[list[dict], dict]:
    """Decodifica atributos e nomes de itens do arquivo OFIS v3."""
    raw = path.read_bytes()
    if raw[:4] != b"OFIS" or raw[4] != 3:
        raise RuntimeError(f"Cabeçalho OFIS inválido em {path}")
    count = struct.unpack_from("<H", raw, 5)[0]
    offset = 7
    items = []
    for _ in range(count):
        record_offset = offset
        item_id, item_type, level, attack, defense, armor, flags, extra = struct.unpack_from(
            "<HBBHHHHB", raw, offset
        )
        offset += 13
        name_length = raw[offset]
        offset += 1
        name = raw[offset : offset + name_length].decode("latin-1")
        offset += name_length
        items.append(
            {
                "id": item_id,
                "nome": name,
                "tipo": item_type,
                "categoria_nivel": level,
                "ataque": attack,
                "defesa": defense,
                "armadura": armor,
                "flags": flags,
                "extra": extra,
                "offset": record_offset,
            }
        )
    if offset != len(raw):
        raise RuntimeError(f"OFIS terminou em {offset}, mas possui {len(raw)} bytes")
    return items, {"versao_cabecalho": raw[4], "itens": count}


def load_item_prices(path: Path) -> tuple[list[list], dict]:
    """Decodifica preços de referência e nomes simplificados do OFIP v1."""
    raw = path.read_bytes()
    if raw[:4] != b"OFIP" or raw[4] != 1:
        raise RuntimeError(f"Cabeçalho OFIP inválido em {path}")
    count = struct.unpack_from("<I", raw, 5)[0]
    offset = 9
    prices = []
    for _ in range(count):
        item_id, price = struct.unpack_from("<HI", raw, offset)
        offset += 6
        name_length = raw[offset]
        offset += 1
        name = raw[offset : offset + name_length].decode("latin-1")
        offset += name_length
        prices.append([item_id, name, price])
    if offset != len(raw):
        raise RuntimeError(f"OFIP terminou em {offset}, mas possui {len(raw)} bytes")
    return prices, {"versao_cabecalho": raw[4], "precos": count}


def load_npc_trades(path: Path) -> tuple[list[dict], dict]:
    """Decodifica NPCs, posições e ofertas do OFNT v1."""
    raw = path.read_bytes()
    if raw[:4] != b"OFNT" or raw[4] != 1:
        raise RuntimeError(f"Cabeçalho OFNT inválido em {path}")
    npc_count = struct.unpack_from("<H", raw, 5)[0]
    offset = 7
    npcs = []
    for _ in range(npc_count):
        name_length = raw[offset]
        offset += 1
        name = raw[offset : offset + name_length].decode("latin-1")
        offset += name_length
        x, y = struct.unpack_from("<HH", raw, offset)
        z = raw[offset + 4]
        offset += 5
        npcs.append({"nome": name, "x": x, "y": y, "z": z, "trade": []})

    trade_count = struct.unpack_from("<I", raw, offset)[0]
    offset += 4
    for _ in range(trade_count):
        packed_item, buy, sell = struct.unpack_from("<III", raw, offset)
        offset += 12
        npc_index, item_id = packed_item >> 16, packed_item & 0xFFFF
        if npc_index >= len(npcs):
            raise RuntimeError(f"OFNT referencia NPC inexistente: {npc_index}")
        npcs[npc_index]["trade"].append([item_id, buy, sell])
    if offset != len(raw):
        raise RuntimeError(f"OFNT terminou em {offset}, mas possui {len(raw)} bytes")
    return npcs, {
        "versao_cabecalho": raw[4],
        "npcs": npc_count,
        "ofertas": trade_count,
    }


def apply_trade_overrides(data: dict, overrides: list[dict]) -> list[dict]:
    """Aplica preços confirmados sem alterar outros NPCs ou preços de referência."""
    npcs = {npc.get("nome", "").casefold(): npc for npc in data.get("npcs", [])}
    applied = []
    for override in overrides:
        npc_name = str(override.get("npc", "")).strip()
        item_id = int(override["item_id"])
        npc = npcs.get(npc_name.casefold())
        if npc is None:
            raise RuntimeError(f"NPC do complemento não encontrado: {npc_name}")

        trade = npc.setdefault("trade", [])
        row = next((entry for entry in trade if entry[0] == item_id), None)
        if row is None:
            row = [item_id, 0, 0]
            trade.append(row)
        if "player_buys" in override:
            row[1] = int(override["player_buys"])
        if "player_sells" in override:
            row[2] = int(override["player_sells"])
        applied.append(override)
    return applied


def merge_manual_npcs(data: dict, additions: list[dict]) -> list[dict]:
    """Mescla NPCs confirmados que não aparecem no arquivo de comércio."""
    npcs = data.setdefault("npcs", [])
    by_name = {npc.get("nome", "").casefold(): npc for npc in npcs}
    applied = []
    for addition in additions:
        name = str(addition.get("nome", "")).strip()
        if not name:
            raise RuntimeError("NPC manual sem nome")
        npc = by_name.get(name.casefold())
        if npc is None:
            npc = {
                "nome": name,
                "x": int(addition["x"]),
                "y": int(addition["y"]),
                "z": int(addition["z"]),
                "trade": [],
            }
            npcs.append(npc)
            by_name[name.casefold()] = npc
        for field in ("x", "y", "z"):
            npc[field] = int(addition[field])
        for field in ("descricao", "fonte", "posicao_aproximada"):
            if field in addition:
                npc[field] = addition[field]
        npc.setdefault("trade", [])
        applied.append(npc)
    return applied


def fingerprint_file(path: Path) -> dict:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"arquivo": path.name, "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def fingerprints(assets: Path) -> list[dict]:
    return [fingerprint_file(path) for path in sorted(p for p in assets.iterdir() if p.is_file())]


def read_u16(raw: bytes, offset: int) -> tuple[int, int]:
    return struct.unpack_from("<H", raw, offset)[0], offset + 2


def load_spawns(path: Path, previous: list[dict]) -> tuple[list[dict], list[list], dict]:
    """Decode creatures, loot and positions from the OFSP v2 file."""
    raw = path.read_bytes()
    if raw[:4] != b"OFSP":
        raise RuntimeError(f"Cabeçalho OFSP inválido em {path}")
    version = struct.unpack_from("<I", raw, 4)[0]
    count = struct.unpack_from("<H", raw, 8)[0]
    offset = 10
    old_names = {row.get("nome", "").casefold(): row.get("nome", "") for row in previous}
    creatures = []
    loot_total = 0
    for index in range(count):
        record_offset = offset
        name_length = raw[offset]
        offset += 1
        source_name = raw[offset : offset + name_length].decode("latin-1")
        offset += name_length
        looktype, offset = read_u16(raw, offset)
        colors = list(raw[offset : offset + 4])
        offset += 4
        health, experience = struct.unpack_from("<II", raw, offset)
        offset += 8
        loot_count, offset = read_u16(raw, offset)
        loot = []
        for _ in range(loot_count):
            item_id, chance, maximum = struct.unpack_from("<HHH", raw, offset)
            offset += 6
            item_name_length = raw[offset]
            offset += 1
            item_name = raw[offset : offset + item_name_length].decode("latin-1")
            offset += item_name_length
            loot.append(
                {
                    "id": item_id,
                    "nome": item_name,
                    "chance_bruta": chance,
                    "quantidade_maxima": maximum,
                }
            )
        loot_total += len(loot)
        display_name = old_names.get(source_name.casefold(), source_name.title())
        creatures.append(
            {
                "indice": index,
                "nome": display_name,
                "vida": health,
                "experiencia": experience,
                "looktype": looktype,
                "cores": colors,
                "offset": record_offset,
                "loot": loot,
            }
        )

    position_count = struct.unpack_from("<I", raw, offset)[0]
    offset += 4
    positions = []
    for _ in range(position_count):
        creature, x, y, packed_floor = struct.unpack_from("<HHHH", raw, offset)
        offset += 8
        positions.append([creature, x, y, packed_floor & 0xFF, packed_floor >> 8])
    if offset != len(raw):
        raise RuntimeError(f"OFSP terminou em {offset}, mas possui {len(raw)} bytes")
    return creatures, positions, {
        "versao_cabecalho": version,
        "criaturas": count,
        "loot": loot_total,
        "localizacoes": position_count,
    }


DAT_ATTRIBUTE_BYTES = {0: 2, 8: 2, 9: 2, 21: 4, 24: 4, 25: 2, 28: 2, 29: 2}


def load_dat(path: Path, previous: list[dict]) -> tuple[list[dict], dict]:
    """Decode the classic DAT object table used by this client."""
    raw = path.read_bytes()
    signature, last_item, appearances, effects, missiles = struct.unpack_from("<IHHHH", raw, 0)
    offset = 12
    old_names = {(row["categoria"], row["id"]): row.get("nome", "") for row in previous}
    objects = []
    sections = (
        ("Item", 100, last_item),
        ("Aparência", 1, appearances),
        ("Efeito", 1, effects),
        ("Projétil", 1, missiles),
    )
    for category, first_id, last_id in sections:
        for object_id in range(first_id, last_id + 1):
            record_offset = offset
            attributes = {}
            while raw[offset] != 0xFF:
                code = raw[offset]
                offset += 1
                byte_count = DAT_ATTRIBUTE_BYTES.get(code, 0)
                if byte_count:
                    values = list(struct.unpack_from("<" + "H" * (byte_count // 2), raw, offset))
                    offset += byte_count
                    attributes[str(code)] = values
                else:
                    attributes[str(code)] = True
            offset += 1
            width, height = raw[offset : offset + 2]
            offset += 2
            exact_size = None
            if width > 1 or height > 1:
                exact_size = raw[offset]
                offset += 1
            layers, pattern_x, pattern_y, pattern_z, frames = raw[offset : offset + 5]
            offset += 5
            sprite_count = width * height * layers * pattern_x * pattern_y * pattern_z * frames
            sprites = list(struct.unpack_from("<" + "H" * sprite_count, raw, offset))
            offset += sprite_count * 2
            objects.append(
                {
                    "categoria": category,
                    "id": object_id,
                    "offset": record_offset,
                    "atributos": attributes,
                    "largura": width,
                    "altura": height,
                    "tamanho_exato": exact_size,
                    "camadas": layers,
                    "padrao_x": pattern_x,
                    "padrao_y": pattern_y,
                    "padrao_z": pattern_z,
                    "frames": frames,
                    "sprites": sprites,
                    "nome": old_names.get((category, object_id), ""),
                }
            )
    if offset != len(raw):
        raise RuntimeError(f"DAT terminou em {offset}, mas possui {len(raw)} bytes")
    return objects, {
        "assinatura": f"{signature:08X}",
        "objetos": len(objects),
        "ultimo_id_item": last_item,
        "aparencias": appearances,
        "efeitos": effects,
        "projeteis": missiles,
    }


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))


def automap_png(colors: bytes) -> str:
    """Render the client's color[x][y] byte matrix as an indexed PNG."""
    if len(colors) != 256 * 256:
        raise ValueError("Bloco de cores do Automap deve ter 65536 bytes")
    palette = bytearray()
    for color in range(256):
        if color == 0:
            palette.extend((0, 0, 0))
        else:
            palette.extend(((color // 36) % 6 * 51, (color // 6) % 6 * 51, color % 6 * 51))
    scanlines = bytearray()
    for y in range(256):
        scanlines.append(0)
        scanlines.extend(colors[x * 256 + y] for x in range(256))
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 256, 256, 8, 3, 0, 0, 0)
    png = (
        signature
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"PLTE", bytes(palette))
        + png_chunk(b"IDAT", zlib.compress(bytes(scanlines), 9))
        + png_chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode("ascii")


def rgba_png(width: int, height: int, pixels: bytes) -> str:
    scanlines = bytearray()
    stride = width * 4
    for y in range(height):
        scanlines.append(0)
        scanlines.extend(pixels[y * stride : (y + 1) * stride])
    png = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(bytes(scanlines), 9))
        + png_chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode("ascii")


def load_sprite(raw: bytes, sprite_id: int) -> bytes:
    count = struct.unpack_from("<H", raw, 4)[0]
    pixels = bytearray(32 * 32 * 4)
    if sprite_id <= 0 or sprite_id > count:
        return bytes(pixels)
    offset = struct.unpack_from("<I", raw, 6 + (sprite_id - 1) * 4)[0]
    if not offset:
        return bytes(pixels)
    offset += 3  # transparent color key
    data_size = struct.unpack_from("<H", raw, offset)[0]
    offset += 2
    end = offset + data_size
    pixel = 0
    while offset + 4 <= end and pixel < 1024:
        transparent, colored = struct.unpack_from("<HH", raw, offset)
        offset += 4
        pixel += transparent
        for _ in range(colored):
            if offset + 3 > end or pixel >= 1024:
                break
            red, green, blue = raw[offset : offset + 3]
            offset += 3
            target = pixel * 4
            pixels[target : target + 4] = bytes((red, green, blue, 255))
            pixel += 1
    return bytes(pixels)


def object_preview(raw_spr: bytes, obj: dict) -> bytes:
    canvas = bytearray(64 * 64 * 4)
    width = min(obj["largura"], 2)
    height = min(obj["altura"], 2)
    for tile_y in range(height):
        for tile_x in range(width):
            sprite_index = tile_y * obj["largura"] + tile_x
            if sprite_index >= len(obj["sprites"]):
                continue
            sprite = load_sprite(raw_spr, obj["sprites"][sprite_index])
            destination_x = (2 - width) * 16 + (width - tile_x - 1) * 32
            destination_y = (2 - height) * 16 + (height - tile_y - 1) * 32
            for y in range(32):
                for x in range(32):
                    source = (y * 32 + x) * 4
                    if sprite[source + 3] == 0:
                        continue
                    target = ((destination_y + y) * 64 + destination_x + x) * 4
                    canvas[target : target + 4] = sprite[source : source + 4]
    return bytes(canvas)


def add_missing_previews(data: dict, objects: list[dict], spr_path: Path) -> int:
    """Add previews for newly introduced DAT items and creature appearances."""
    old_object_keys = {(row["categoria"], row["id"]) for row in data.get("objetos", [])}
    wanted = []
    for obj in objects:
        key = None
        if obj["categoria"] == "Item" and ("Item", obj["id"]) not in old_object_keys:
            key = f"i{obj['id']}"
        elif obj["categoria"] == "Aparência" and any(
            creature["looktype"] == obj["id"] for creature in data.get("criaturas", [])
        ):
            key = f"a{obj['id']}"
        if key and key not in data["imagens"]:
            wanted.append((key, obj))
    if not wanted:
        return 0
    raw_spr = spr_path.read_bytes()
    columns = min(8, len(wanted))
    rows = (len(wanted) + columns - 1) // columns
    atlas = bytearray(columns * 64 * rows * 64 * 4)
    for index, (key, obj) in enumerate(wanted):
        preview = object_preview(raw_spr, obj)
        cell_x = index % columns * 64
        cell_y = index // columns * 64
        for y in range(64):
            source = y * 64 * 4
            target = ((cell_y + y) * columns * 64 + cell_x) * 4
            atlas[target : target + 64 * 4] = preview[source : source + 64 * 4]
        data["imagens"][key] = [len(data["atlas"]), cell_x, cell_y]
    data["atlas"].append(rgba_png(columns * 64, rows * 64, bytes(atlas)))
    return len(wanted)


def load_client_automap(automap: Path) -> tuple[list[list], dict]:
    blocks = []
    digest = hashlib.sha256()
    pattern = re.compile(r"^(\d{3})(\d{3})(\d{2})\.map$", re.I)
    for path in sorted(automap.glob("*.map")):
        match = pattern.match(path.name)
        if not match:
            continue
        raw = path.read_bytes()
        if len(raw) < 256 * 256 * 2:
            continue
        x, y, z = map(int, match.groups())
        digest.update(path.name.encode("ascii"))
        digest.update(raw[: 256 * 256 * 2])
        blocks.append([x, y, z, automap_png(raw[: 256 * 256])])
    if not blocks:
        raise RuntimeError(f"Nenhum bloco .map válido encontrado em {automap}")
    floors = sorted({block[2] for block in blocks})
    return blocks, {
        "fonte": "Automap/*.map (arquivos efetivamente usados pelo Tibia.exe)",
        "sha256": digest.hexdigest(),
        "blocos": len(blocks),
        "andares": floors,
        "verificado_em": dt.date.today().isoformat(),
    }


def patch_javascript(html: str) -> str:
    html = re.sub(r"Tibia Atlas v1\.\d+", "Tibia Atlas v1.16", html)
    html = re.sub(r"versão 1\.\d+", "versão 1.16", html)
    html = re.sub(r"let tab='(?:creatures|changes)'", "let tab='changes'", html, count=1)
    replacements = [
        (
            "const names=new Map(D.itens.map(x=>[x.id,x.nome]))",
            "const corpseName=n=>/^(?:(?:a|an) )?(?:dead|slain)\\b|^(?:the )?remains of\\b|^(?:(?:a|an) )?corpse\\b/i.test(String(n||'').trim()),names=new Map(D.itens.map(x=>[x.id,x.nome]))",
        ),
        (
            "const allItems=[...names].map(([id,nome])=>({...items.get(id),id,nome})).sort",
            "const allItems=[...names].map(([id,nome])=>({...items.get(id),id,nome})).filter(x=>!corpseName(x.nome)).sort",
        ),
        (
            "['bosses','Bosses e rotas'],['objects','Objetos DAT']",
            "['bosses','Bosses e rotas'],...(D.quests?.length?[['quests','Quests']]:[])",
        ),
        (
            "if(tab==='bosses'){s.innerHTML=bosses();return}",
            "if(tab==='bosses'){s.innerHTML=bosses();return}if(tab==='quests'){s.innerHTML=quests();return}",
        ),
        (
            "const metric=(k,v)=>`<div class=\"number\"><small>${k}</small><b>${v}</b></div>`;",
            "const metric=(k,v)=>`<div class=\"number\"><small>${k}</small><b>${v}</b></div>`;const itemDescription=(id,i)=>{let attrs=[];if(i.ataque)attrs.push(`Atk:${i.ataque}`);if(i.defesa)attrs.push(`Def:${i.defesa}`);if(i.armadura)attrs.push(`Arm:${i.armadura}`);let lines=[`You see ${name(id)}${attrs.length?' ('+attrs.join(', ')+')':''}.`];if(i.categoria_nivel!=null)lines.push(`Classification: ${i.categoria_nivel}.`);if(i.peso_oz!=null)lines.push(`It weighs ${Number(i.peso_oz).toFixed(2)} oz.`);for(const [kind,value] of Object.entries(i.protecoes||{}))lines.push(`protection ${kind} ${Number(value)>=0?'+':''}${value}%.`);return lines.join('\\n')};",
        ),
        (
            "<div class=\"numbers\">${metric('Ataque',i.ataque??'—')}${metric('Defesa',i.defesa??'—')}${metric('Armadura',i.armadura??'—')}${metric('Preço de ref.',prices.has(id)?fmt(prices.get(id))+' gp':'—')}</div><h3>NPCs",
            "<div class=\"numbers\">${metric('Ataque',i.ataque??'—')}${metric('Defesa',i.defesa??'—')}${metric('Armadura',i.armadura??'—')}${metric('Preço de ref.',prices.has(id)?fmt(prices.get(id))+' gp':'—')}</div><h3>Descrição</h3><pre>${esc(itemDescription(id,i))}</pre>${i.descricao_fonte?`<p class=\"muted\">Complemento: ${esc(i.descricao_fonte)}</p>`:''}<h3>NPCs",
        ),
        (
            "}else if(tab==='npcs'){let n=D.npcs[sel];if(!n)return;el.innerHTML=`<h2>${esc(n.nome)}</h2><p>${n.x}, ${n.y}, ${n.z} · ${n.trade.length} ofertas ${mapLink(n.x,n.y,n.z)}</p><h3>Comércio</h3>",
            "}else if(tab==='npcs'){let n=D.npcs[sel];if(!n)return;el.innerHTML=`<h2>${esc(n.nome)}</h2><p>${n.x}, ${n.y}, ${n.z}${n.posicao_aproximada?' · posição aproximada':''} · ${n.trade.length} ofertas ${mapLink(n.x,n.y,n.z)}</p>${n.descricao?`<p>${esc(n.descricao)}</p>`:''}${n.fonte?`<p class=\"muted\">Fonte: ${esc(n.fonte)}</p>`:''}<h3>Comércio</h3>",
        ),
        (
            "function bosses(){return `",
            "function quests(){return `<div class=\"panel\"><h2>Quests e recompensas confirmadas</h2><p class=\"muted\">Somente baús documentados; questnav.ofnv contém rotas, não recompensas.</p>${D.quests.map(q=>`<div class=\"section\"><h3>${esc(q.nome)}</h3>${q.coordenada?`<p>${q.coordenada.join(', ')} ${mapLink(...q.coordenada)}</p>`:''}${table(['Recompensa','Quantidade'],(q.recompensas||[]).map(r=>[r.id?(spr('i'+r.id)+iLink(r.id)):esc(r.nome),r.quantidade||1]))}${q.notas?`<p>${esc(q.notas)}</p>`:''}<small class=\"muted\">Fonte: ${esc(q.fonte||'não informada')}</small></div>`).join('')}</div>`}\nfunction bosses(){return `",
        ),
        (
            ".note{border-left:3px solid var(--gold);padding:8px 12px;color:var(--mut);background:#172019;font-size:13px;margin:10px 0}.legend{",
            ".note{border-left:3px solid var(--gold);padding:8px 12px;color:var(--mut);background:#172019;font-size:13px;margin:10px 0}.change-page{display:grid;gap:18px}.change-heading{padding:24px;border:1px solid #5b4a2d;border-radius:12px;background:linear-gradient(135deg,#273a2d,#1a241e 65%,#33291b)}.change-heading .eyebrow{letter-spacing:2px;font-size:10px;font-weight:800;color:#a6c6a7}.change-heading h2{font:700 28px Georgia,serif;color:var(--gold);margin-bottom:6px}.change-release{background:var(--panel);border:1px solid var(--edge);border-radius:12px;padding:20px}.change-release.latest{border-color:#80683d;box-shadow:0 10px 30px #0004}.change-top{display:flex;align-items:flex-start;justify-content:space-between;gap:15px}.change-version{display:inline-block;padding:5px 9px;border-radius:999px;background:var(--gold);color:#20190d;font-weight:800;font-size:12px}.change-date{color:var(--mut);font-size:12px}.change-release h3{font-size:21px;margin:12px 0 5px}.change-metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:9px;margin:17px 0}.change-metric{padding:12px;border:1px solid var(--edge);border-radius:8px;background:#121b15}.change-metric strong{display:block;color:var(--gold);font-size:21px}.change-metric small{color:var(--mut)}.change-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px;margin-top:15px}.change-group{padding:15px;border:1px solid var(--edge);border-radius:9px;background:#151e18}.change-group-head{display:flex;align-items:center;gap:8px;margin-bottom:10px}.change-group-head h3{margin:0;font-size:15px}.change-badge{padding:3px 7px;border-radius:999px;background:#2d4635;color:#9ee2b4;font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.5px}.change-badge.ajuste{background:#493c25;color:#f3cf85}.change-badge.mapa{background:#243f49;color:#8bd9e8}.change-badge.dados{background:#352e4c;color:#c7b9ff}.change-list{display:grid;gap:10px}.change-entry{padding-top:10px;border-top:1px solid #304035}.change-entry:first-child{padding-top:0;border-top:0}.change-entry strong{display:block}.change-entry span{display:block;color:var(--mut);font-size:13px;margin-top:2px}.change-release.older{padding:16px}.change-release.older .change-groups{grid-template-columns:1fr}.legend{",
        ),
        (
            "const tabs=[['creatures','Criaturas']",
            "const tabs=[['changes','Últimas alterações'],['creatures','Criaturas']",
        ),
        (
            "let s=$('#screen');if(tab==='map')",
            "let s=$('#screen');if(tab==='changes'){s.innerHTML=changes();return}if(tab==='map')",
        ),
        (
            "function quests(){return `",
            "function changes(){let updates=D.alteracoes||[];if(!updates.length)return `<div class=\"panel\"><h2>Últimas alterações</h2><p class=\"muted\">Nenhuma alteração registrada.</p></div>`;return `<div class=\"change-page\"><div class=\"change-heading\"><small class=\"eyebrow\">HISTÓRICO DO ATLAS</small><h2>Últimas alterações</h2><p class=\"muted\">Veja novas áreas, respawns, criaturas, itens e outras mudanças de jogo.</p></div>${updates.map((u,index)=>`<article class=\"change-release ${index===0?'latest':'older'}\"><div class=\"change-top\"><span class=\"change-version\">${esc(u.versao)}</span><span class=\"change-date\">${esc(u.data)}</span></div><h3>${esc(u.titulo)}</h3><p class=\"muted\">${esc(u.resumo)}</p>${u.destaques?.length?`<div class=\"change-metrics\">${u.destaques.map(d=>`<div class=\"change-metric\"><strong>${esc(d.valor)}</strong><small>${esc(d.rotulo)}</small></div>`).join('')}</div>`:''}${u.grupos?.length?`<div class=\"change-groups\">${u.grupos.map(g=>`<section class=\"change-group\"><div class=\"change-group-head\"><span class=\"change-badge ${esc(g.tipo)}\">${esc(g.tipo)}</span><h3>${esc(g.titulo)}</h3></div><div class=\"change-list\">${g.itens.map(i=>`<div class=\"change-entry\"><strong>${esc(i.nome)}</strong><span>${esc(i.texto)}</span></div>`).join('')}</div></section>`).join('')}</div>`:''}</article>`).join('')}</div>`}\nfunction quests(){return `",
        ),
        (
            "let M=null;const chunks=new Map(D.mapas.map",
            "let M=null;const mapFloors=[...new Set(D.mapas.map(a=>a[2]))].sort((a,b)=>a-b),chunks=new Map(D.mapas.map",
        ),
        (
            "${Array.from({length:16},(_,i)=>`<option value=\"${i}\">${i}</option>`).join('')}",
            "${mapFloors.map(z=>`<option value=\"${z}\">${z}</option>`).join('')}",
        ),
        (
            "Minimapa original:",
            "Minimapa efetivamente usado pelo Tibia.exe:",
        ),
        (
            "dados do pacote Assets",
            "dados de Assets e Automap",
        ),
        (
            ".toolbar input[type=search]{flex:1;min-width:200px}",
            ".toolbar input[type=search]{flex:1;min-width:200px}.toolbar input[type=number]{width:108px}",
        ),
        (
            "let tab='changes',q='',page=0,sel=0,sort='name',lastMap=null;",
            "let tab='changes',q='',page=0,sel=0,sort='name',lastMap=null,creatureFilters={hpMin:'',hpMax:'',xpMin:'',xpMax:''};",
        ),
        (
            "let opt=tab==='creatures'?'<select id=\"sort\"><option value=\"name\">Nome A–Z</option><option value=\"hp\">Maior vida</option><option value=\"xp\">Maior XP</option></select>'",
            "let opt=tab==='creatures'?'<select id=\"sort\"><option value=\"name\">Nome A–Z</option><option value=\"hp\">Maior vida</option><option value=\"xp\">Maior XP</option></select><input id=\"hpMin\" type=\"number\" min=\"0\" step=\"1\" placeholder=\"HP mín.\" aria-label=\"HP mínimo\"><input id=\"hpMax\" type=\"number\" min=\"0\" step=\"1\" placeholder=\"HP máx.\" aria-label=\"HP máximo\"><input id=\"xpMin\" type=\"number\" min=\"0\" step=\"1\" placeholder=\"XP mín.\" aria-label=\"Experiência mínima\"><input id=\"xpMax\" type=\"number\" min=\"0\" step=\"1\" placeholder=\"XP máx.\" aria-label=\"Experiência máxima\"><button id=\"clearCreatureFilters\" type=\"button\">Limpar</button>'",
        ),
        (
            "if($('#sort')){$('#sort').value=sort;$('#sort').onchange=e=>{sort=e.target.value;page=0;updateList()}}updateList();detail()",
            "if($('#sort')){$('#sort').value=sort;$('#sort').onchange=e=>{sort=e.target.value;page=0;updateList()}}if(tab==='creatures'){for(const id of Object.keys(creatureFilters)){let input=$('#'+id);input.value=creatureFilters[id];input.oninput=e=>{creatureFilters[id]=e.target.value;page=0;updateList()}}$('#clearCreatureFilters').onclick=()=>{for(const id of Object.keys(creatureFilters)){creatureFilters[id]='';$('#'+id).value=''}page=0;updateList()}}updateList();detail()",
        ),
        (
            "if(tab==='creatures'){a=D.criaturas.filter(c=>match(c.nome)||c.loot.some(l=>match(l.nome)));",
            "if(tab==='creatures'){a=D.criaturas.filter(c=>(creatureFilters.hpMin===''||c.vida>=+creatureFilters.hpMin)&&(creatureFilters.hpMax===''||c.vida<=+creatureFilters.hpMax)&&(creatureFilters.xpMin===''||c.experiencia>=+creatureFilters.xpMin)&&(creatureFilters.xpMax===''||c.experiencia<=+creatureFilters.xpMax)&&(match(c.nome)||c.loot.some(l=>match(l.nome))));",
        ),
        (
            ".mapcontrols input[type=checkbox]{width:auto;margin-right:4px}",
            ".mapcontrols input[type=checkbox]{width:auto;margin-right:4px}.zoom-control{display:flex;align-items:center;gap:8px;padding:0 4px}.zoom-control input[type=range]{width:clamp(130px,18vw,240px);padding:0;border:0;background:transparent;accent-color:var(--gold)}",
        ),
        (
            "<button id=\"zoomIn\" title=\"Aumentar zoom\">+</button><button id=\"zoomOut\" title=\"Diminuir zoom\">−</button><button id=\"fitMap\">Enquadrar</button>",
            "<button id=\"floorUp\" title=\"Ir para o andar superior\">Subir 1 andar</button><button id=\"floorDown\" title=\"Ir para o andar inferior\">Descer 1 andar</button><label class=\"zoom-control\">Zoom <input id=\"zoomRange\" type=\"range\" min=\"0\" max=\"100\" step=\"1\" aria-label=\"Escala do zoom\"></label><button id=\"fitMap\">Enquadrar</button>",
        ),
        (
            "function queueDraw(){if(raf)return;",
            "const zoomMin=.035,zoomMax=18,zoomToSlider=s=>Math.round(100*Math.log(s/zoomMin)/Math.log(zoomMax/zoomMin)),sliderToZoom=v=>zoomMin*Math.pow(zoomMax/zoomMin,v/100);function syncMapControls(){if(!M)return;let range=$('#zoomRange'),up=$('#floorUp'),down=$('#floorDown');if(range)range.value=zoomToSlider(M.scale);if(up)up.disabled=M.z<=mapFloors[0];if(down)down.disabled=M.z>=mapFloors[mapFloors.length-1]}function moveFloor(delta){let i=mapFloors.indexOf(M.z);if(i<0)i=0;let next=mapFloors[Math.max(0,Math.min(mapFloors.length-1,i+delta))];if(next===M.z)return;M.z=next;M.selected=null;if($('#mapFloor'))$('#mapFloor').value=next;if($('#floorSelect'))$('#floorSelect').value=next;fit();draw()}function queueDraw(){if(raf)return;",
        ),
        (
            "function draw(){if(!M||!M.canvas.isConnected)return;",
            "function draw(){syncMapControls();if(!M||!M.canvas.isConnected)return;",
        ),
        (
            "$('#fitMap').onclick=()=>{M.selected=null;fit();draw()};$('#zoomIn').onclick=()=>{M.scale=Math.min(18,M.scale*1.5);draw()};$('#zoomOut').onclick=()=>{M.scale=Math.max(.035,M.scale/1.5);draw()};let drag=null;",
            "$('#fitMap').onclick=()=>{M.selected=null;fit();draw()};$('#floorUp').onclick=()=>moveFloor(-1);$('#floorDown').onclick=()=>moveFloor(1);$('#zoomRange').oninput=e=>{M.scale=sliderToZoom(+e.target.value);draw()};let drag=null;",
        ),
    ]
    for old, new in replacements:
        if new in html:
            continue
        if old not in html:
            raise RuntimeError(f"Trecho esperado não encontrado: {old[:90]}")
        html = html.replace(old, new, 1)
    html = html.replace(
        "Veja o que mudou nos dados do cliente e nos recursos do site.",
        "Veja novas áreas, respawns, criaturas, itens e outras mudanças de jogo.",
    )
    html = html.replace(
        ",['objects','Objetos DAT'],['about','Dados técnicos']",
        "",
    )
    html = html.replace(
        '<details class="section"><summary>Dados técnicos</summary><pre>${esc(JSON.stringify({atributos:i,dat:o},null,2))}</pre></details>',
        "",
    )
    while html.count("function changes(){") > 1:
        first = html.find("function changes(){")
        second = html.find("function changes(){", first + 1)
        html = html[:first] + html[second:]
    return html


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--automap", type=Path, required=True)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--descriptions", type=Path, required=True)
    parser.add_argument("--quests", type=Path, required=True)
    parser.add_argument("--manual-npcs", type=Path, required=True)
    parser.add_argument("--changes", type=Path, required=True)
    parser.add_argument("--trade-overrides", type=Path, required=True)
    args = parser.parse_args()

    html = args.html.read_text(encoding="utf-8")
    match = DATA_RE.search(html)
    if not match:
        raise RuntimeError("Bloco JSON do atlas não encontrado")
    data = json.loads(match.group(2))

    data["criaturas"], data["pos"], spawn_metadata = load_spawns(
        args.assets / "spawns.ofsp", data.get("criaturas", [])
    )
    data["itens"], item_stats_metadata = load_item_stats(args.assets / "itemstats.ofis")
    data["precos"], item_price_metadata = load_item_prices(args.assets / "itemprices.ofip")
    data["npcs"], npc_trade_metadata = load_npc_trades(args.assets / "npctrade.ofnt")
    manual_npcs = load_json(args.manual_npcs, {"npcs": []}).get("npcs", [])
    applied_manual_npcs = merge_manual_npcs(data, manual_npcs)
    npc_trade_metadata["npcs_manuais"] = len(applied_manual_npcs)
    npc_trade_metadata["npcs_total"] = len(data["npcs"])
    objects, dat_metadata = load_dat(args.assets / "Tibia.dat", data.get("objetos", []))
    previews_added = add_missing_previews(data, objects, args.assets / "Tibia.spr")
    data["objetos"] = objects
    data.setdefault("metadados", {})["spawns.ofsp"] = spawn_metadata
    data["metadados"]["Tibia.dat"] = dat_metadata
    data["metadados"]["itemstats.ofis"] = item_stats_metadata
    data["metadados"]["itemprices.ofip"] = item_price_metadata
    data["metadados"]["npctrade.ofnt"] = npc_trade_metadata
    spr_raw = (args.assets / "Tibia.spr").read_bytes()
    data["sprite_count"] = struct.unpack_from("<H", spr_raw, 4)[0]

    before = len(data.get("itens", []))
    data["itens"] = [item for item in data.get("itens", []) if not is_corpse(item.get("nome", ""))]
    removed = before - len(data["itens"])

    descriptions = load_json(args.descriptions, {"items": []}).get("items", [])
    by_id = {item["id"]: item for item in data["itens"]}
    for extra in descriptions:
        item = by_id.get(extra.get("id"))
        if not item:
            continue
        if "peso_oz" in extra:
            item["peso_oz"] = extra["peso_oz"]
        if "protecoes" in extra:
            item["protecoes"] = extra["protecoes"]
        item["descricao_fonte"] = extra.get("fonte", "complemento confirmado")

    data["quests"] = load_json(args.quests, {"quests": []}).get("quests", [])
    data["alteracoes"] = load_json(args.changes, {"alteracoes": []}).get("alteracoes", [])
    trade_overrides = load_json(args.trade_overrides, {"overrides": []}).get("overrides", [])
    applied_trade_overrides = apply_trade_overrides(data, trade_overrides)
    data["mapas"], data["mapa_fonte"] = load_client_automap(args.automap)
    hashes = fingerprints(args.assets)
    data["asset_fingerprints"] = hashes
    data.pop("cliente", None)
    data["arquivos"] = [[row["arquivo"], row["bytes"]] for row in hashes]

    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = html[: match.start(2)] + encoded + html[match.end(2) :]
    html = patch_javascript(html)
    args.html.write_text(html, encoding="utf-8", newline="\n")
    print(f"HTML atualizado: {args.html}")
    print(f"Corpos removidos da aba Itens: {removed}")
    print(f"Descrições complementares: {len(descriptions)}; quests confirmadas: {len(data['quests'])}")
    print(f"Preços de comércio confirmados: {len(applied_trade_overrides)}")
    print(f"NPCs manuais confirmados: {len(applied_manual_npcs)}")
    print(
        f"OFSP: {len(data['criaturas'])} criaturas, "
        f"{len(data['pos'])} posições; DAT: {len(data['objetos'])} objetos"
    )
    print(
        f"OFIS: {len(data['itens'])} itens sem corpos; OFIP: {len(data['precos'])} preços; "
        f"OFNT + complementos: {len(data['npcs'])} NPCs, "
        f"{sum(len(npc['trade']) for npc in data['npcs'])} ofertas"
    )
    print(f"Prévias novas: {previews_added}; sprites: {data['sprite_count']}")
    print(f"Assets registrados: {len(hashes)}")
    print(f"Automap do Tibia.exe: {len(data['mapas'])} blocos, andares {data['mapa_fonte']['andares']}")


if __name__ == "__main__":
    main()
