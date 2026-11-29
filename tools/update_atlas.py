#!/usr/bin/env python3
"""Atualiza o HTML do Tibia Atlas a partir de Assets e complementos confirmados.

O HTML atual contém o resultado dos decodificadores binários da v1.1. Este
sincronizador aplica as regras editoriais, registra hashes de todos os Assets e
mescla dados que não existem nos arquivos do cliente (peso, proteções e baús).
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


def fingerprints(assets: Path) -> list[dict]:
    result = []
    for path in sorted(p for p in assets.iterdir() if p.is_file()):
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        result.append(
            {"arquivo": path.name, "bytes": path.stat().st_size, "sha256": digest.hexdigest()}
        )
    return result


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
            "['bosses','Bosses e rotas'],...(D.quests?.length?[['quests','Quests']]:[]),['objects','Objetos DAT']",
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
            "function bosses(){return `",
            "function quests(){return `<div class=\"panel\"><h2>Quests e recompensas confirmadas</h2><p class=\"muted\">Somente baús documentados; questnav.ofnv contém rotas, não recompensas.</p>${D.quests.map(q=>`<div class=\"section\"><h3>${esc(q.nome)}</h3>${q.coordenada?`<p>${q.coordenada.join(', ')} ${mapLink(...q.coordenada)}</p>`:''}${table(['Recompensa','Quantidade'],(q.recompensas||[]).map(r=>[r.id?(spr('i'+r.id)+iLink(r.id)):esc(r.nome),r.quantidade||1]))}${q.notas?`<p>${esc(q.notas)}</p>`:''}<small class=\"muted\">Fonte: ${esc(q.fonte||'não informada')}</small></div>`).join('')}</div>`}\nfunction bosses(){return `",
        ),
        (
            "Tibia Atlas v1.3",
            "Tibia Atlas v1.4",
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
            "let tab='creatures',q='',page=0,sel=0,sort='name',lastMap=null;",
            "let tab='creatures',q='',page=0,sel=0,sort='name',lastMap=null,creatureFilters={hpMin:'',hpMax:'',xpMin:'',xpMax:''};",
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
    ]
    for old, new in replacements:
        if new in html:
            continue
        if old not in html:
            raise RuntimeError(f"Trecho esperado não encontrado: {old[:90]}")
        html = html.replace(old, new, 1)
    return html


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--automap", type=Path, required=True)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--descriptions", type=Path, required=True)
    parser.add_argument("--quests", type=Path, required=True)
    args = parser.parse_args()

    html = args.html.read_text(encoding="utf-8")
    match = DATA_RE.search(html)
    if not match:
        raise RuntimeError("Bloco JSON do atlas não encontrado")
    data = json.loads(match.group(2))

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
    data["mapas"], data["mapa_fonte"] = load_client_automap(args.automap)
    hashes = fingerprints(args.assets)
    data["asset_fingerprints"] = hashes
    data["arquivos"] = [[row["arquivo"], row["bytes"]] for row in hashes]

    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = html[: match.start(2)] + encoded + html[match.end(2) :]
    html = patch_javascript(html)
    args.html.write_text(html, encoding="utf-8", newline="\n")
    print(f"HTML atualizado: {args.html}")
    print(f"Corpos removidos da aba Itens: {removed}")
    print(f"Descrições complementares: {len(descriptions)}; quests confirmadas: {len(data['quests'])}")
    print(f"Assets registrados: {len(hashes)}")
    print(f"Automap do Tibia.exe: {len(data['mapas'])} blocos, andares {data['mapa_fonte']['andares']}")


if __name__ == "__main__":
    main()
