#!/usr/bin/env python3
"""Atualiza o HTML do Tibia Atlas a partir de Assets e complementos confirmados.

O HTML atual contém o resultado dos decodificadores binários da v1.1. Este
sincronizador aplica as regras editoriais, registra hashes de todos os Assets e
mescla dados que não existem nos arquivos do cliente (peso, proteções e baús).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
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
            "Tibia Atlas v1.1",
            "Tibia Atlas v1.2",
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


if __name__ == "__main__":
    main()
