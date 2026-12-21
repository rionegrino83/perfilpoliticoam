#!/usr/bin/env python3
"""
Gerador do site de notícias automático.

Lê os feeds RSS/Atom de config.json, guarda um histórico curto em data/items.json
e escreve o site estático em docs/. Só republica TÍTULO + RESUMO CURTO + LINK com o
nome da fonte (nunca o texto completo).

Uso:
    python build.py
    python build.py --config outro.json --out /tmp/site --data /tmp/dados
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

import feedparser

BUILD_VERSION = "1"  # mude para forçar a regeneração de todas as páginas
PLACEHOLDER_DOMAIN = "exemplo.com.br"
ROOT = Path(__file__).resolve().parent

DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
        "sexta-feira", "sábado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]

TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "igshid", "utm_source",
                   "utm_medium", "utm_campaign", "utm_term", "utm_content"}


# --------------------------------------------------------------------------- utilidades

def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "fonte"


def limpar_texto(bruto: str) -> str:
    """Tira HTML, entidades e espaços repetidos."""
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", bruto or "")
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = html.unescape(t)
    t = t.replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


def tirar_boilerplate(t: str) -> str:
    # "O post X apareceu primeiro em Y" / "The post X appeared first on Y" (WordPress)
    t = re.sub(r"(?is)\s*(o post|the post|a postagem)\b.{0,300}?(apareceu primeiro em|appeared first on).*$", "", t)
    t = re.sub(r"\s*\[(…|\.\.\.)\]\s*$", "…", t)
    t = re.sub(r"\s*(Leia mais|Continue lendo|Read more)\W*$", "", t, flags=re.I)
    return t.strip()


def truncar(t: str, limite: int) -> str:
    if len(t) <= limite:
        return t
    corte = t[:limite].rsplit(" ", 1)[0].rstrip(" ,;:.-–—")
    return corte + "…"


def normalizar_url(u: str) -> str:
    u = (u or "").strip()
    try:
        p = urlsplit(u)
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if k.lower() not in TRACKING_PARAMS]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def data_da_entrada(entry) -> datetime | None:
    for chave in ("published_parsed", "updated_parsed", "created_parsed"):
        t = entry.get(chave)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
    return None


def sem_acento(t: str) -> str:
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()


def baixar(url: str, ua: str, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": ua,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(6_000_000)


def rotulo_dia(d: datetime) -> str:
    return f"{DIAS[d.weekday()].capitalize()}, {d.day} de {MESES[d.month - 1]} de {d.year}"


# --------------------------------------------------------------------------- coleta

def item_da_entrada(entry, fonte: str, lim: dict, agora: datetime) -> dict | None:
    link = normalizar_url(entry.get("link") or "")
    titulo = truncar(limpar_texto(entry.get("title") or ""), 220)
    if not link or not titulo:
        return None

    resumo = tirar_boilerplate(limpar_texto(entry.get("summary") or entry.get("description") or ""))
    if resumo.lower().startswith(titulo.lower()):
        resumo = resumo[len(titulo):].lstrip(" .-–—:|")
    if len(resumo) < 40:
        resumo = ""
    resumo = truncar(resumo, lim["resumo_max_caracteres"])

    data = data_da_entrada(entry)
    if data and data > agora + timedelta(minutes=10):
        data = agora  # data no futuro é erro do feed
    return {
        "id": hashlib.sha1(link.encode()).hexdigest()[:16],
        "titulo": titulo,
        "link": link,
        "fonte": fonte,
        "resumo": resumo,
        "data": iso(data) if data else None,
    }


def coletar(cfg: dict, agora: datetime):
    ua = f"Mozilla/5.0 (compatible; AgregadorNoticias/1.0; +https://{cfg['site']['dominio']})"
    lim = cfg["limites"]
    bloqueados = [b.lower() for b in cfg.get("links_bloqueados", [])]
    itens, status = [], {}
    for feed in cfg["feeds"]:
        if not feed.get("enabled", True):
            continue
        nome = feed["nome"]
        try:
            parsed = feedparser.parse(baixar(feed["url"], ua))
            if not parsed.entries:
                raise ValueError("feed sem itens" + (f" ({parsed.bozo_exception})" if parsed.bozo else ""))
            termos = [sem_acento(t) for t in feed.get("termos", [])]  # opcional: só itens sobre o tema
            novos = []
            for e in parsed.entries[: lim["itens_por_fonte"]]:
                it = item_da_entrada(e, nome, lim, agora)
                if not it or any(b in it["link"].lower() for b in bloqueados):
                    continue
                if termos and not any(t in sem_acento(it["titulo"] + " " + it["resumo"]) for t in termos):
                    continue
                novos.append(it)
            itens += novos
            status[nome] = {"ok": True, "itens": len(novos)}
        except Exception as exc:  # um feed quebrado não pode derrubar o site
            status[nome] = {"ok": False, "erro": f"{type(exc).__name__}: {exc}"[:200]}
    return itens, status


def mesclar(antigos: list[dict], novos: list[dict], cfg: dict, agora: datetime) -> list[dict]:
    lim = cfg["limites"]
    ativas = {f["nome"] for f in cfg["feeds"] if f.get("enabled", True)}
    bloqueados = [b.lower() for b in cfg.get("links_bloqueados", [])]
    por_id = {i["id"]: i for i in antigos}
    vistos_agora: set[str] = set()
    for n in novos:
        if n["id"] in vistos_agora:   # mesma matéria em duas fontes: vale a primeira da lista
            continue
        vistos_agora.add(n["id"])
        velho = por_id.get(n["id"], {})
        n["visto"] = velho.get("visto") or iso(agora)
        n["data"] = n["data"] or velho.get("data") or n["visto"]
        por_id[n["id"]] = n
    corte = agora - timedelta(days=lim["max_dias"])
    saida = [
        i for i in por_id.values()
        if i["fonte"] in ativas                       # tirar uma fonte do config remove os itens dela
        and from_iso(i["data"]) >= corte
        and not any(b in i["link"].lower() for b in bloqueados)
    ]
    saida.sort(key=lambda i: i["data"], reverse=True)
    return saida[: lim["max_itens_total"]]


# --------------------------------------------------------------------------- páginas

CSS = """
:root{--bg:#f6f7f5;--card:#fff;--tx:#17201b;--mut:#5c6860;--ac:#0d6b3f;--bd:#dfe5e0}
@media(prefers-color-scheme:dark){:root{--bg:#101512;--card:#171e19;--tx:#e8eee9;--mut:#9aa8a0;--ac:#4cc789;--bd:#26302a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--ac)}header,main,footer{max-width:760px;margin:0 auto;padding:0 16px}
header{padding-top:28px;padding-bottom:8px}header h1{margin:0;font-size:1.7rem;line-height:1.2}
header h1 a{color:inherit;text-decoration:none}.slogan{margin:.2rem 0 0;color:var(--mut)}
.atual{font-size:.85rem;color:var(--mut);margin:.6rem 0 0}
.nota{background:var(--card);border:1px solid var(--bd);border-left:4px solid var(--ac);padding:12px 14px;border-radius:8px;margin:16px 0}
nav.filtros{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0 4px}
nav.filtros button{font:inherit;font-size:.85rem;padding:5px 12px;border-radius:999px;border:1px solid var(--bd);background:var(--card);color:var(--tx);cursor:pointer}
nav.filtros button[aria-pressed=true]{background:var(--ac);color:#fff;border-color:var(--ac)}
.dia h2{font-size:.95rem;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:28px 0 10px;font-weight:600}
.item{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px 16px;margin:0 0 10px}
.item[hidden],.dia[hidden]{display:none}
.meta{font-size:.8rem;color:var(--mut);display:flex;gap:6px;align-items:center}.fonte{font-weight:600;color:var(--ac)}
.item h3{margin:4px 0 6px;font-size:1.08rem;line-height:1.35}.item h3 a{color:inherit;text-decoration:none}
.item h3 a:hover{text-decoration:underline}.item p{margin:0 0 8px;color:var(--mut);font-size:.95rem}
.mais{font-size:.85rem;text-decoration:none;font-weight:600}
footer{padding:28px 16px 40px;color:var(--mut);font-size:.85rem}
.pagina{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:8px 20px 16px;margin:16px 0}
"""

JS_FILTRO = """(function(){var b=document.querySelectorAll('[data-filtro]'),a=document.querySelectorAll('.item'),d=document.querySelectorAll('.dia');
b.forEach(function(x){x.addEventListener('click',function(){var f=x.dataset.filtro;
b.forEach(function(y){y.setAttribute('aria-pressed',y===x?'true':'false')});
a.forEach(function(i){i.hidden=!(f==='todas'||i.dataset.fonte===f)});
d.forEach(function(s){s.hidden=!s.querySelector('.item:not([hidden])')})})})})();"""


def esc(t: str) -> str:
    return html.escape(t, quote=True)


def base_url(cfg: dict) -> str:
    dom = cfg["site"]["dominio"]
    return "" if dom == PLACEHOLDER_DOMAIN else f"https://{dom}"


def moldura(cfg: dict, titulo_pag: str, descricao: str, caminho: str, corpo: str, extra_js: str = "") -> str:
    s = cfg["site"]
    base = base_url(cfg)
    canonical = f'<link rel="canonical" href="{esc(base + caminho)}">' if base else ""
    og_url = f'<meta property="og:url" content="{esc(base + caminho)}">' if base else ""
    beacon = ""
    if s.get("cloudflare_beacon_token"):
        beacon = ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
                  f'data-cf-beacon=\'{{"token": "{esc(s["cloudflare_beacon_token"])}"}}\'></script>')
    feed_link = f'<link rel="alternate" type="application/rss+xml" title="{esc(s["nome"])}" href="{esc(base)}/feed.xml">'
    return f"""<!doctype html>
<html lang="{esc(s['idioma'])}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(titulo_pag)}</title>
<meta name="description" content="{esc(descricao)}">
{canonical}
{feed_link}
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(s['nome'])}">
<meta property="og:title" content="{esc(titulo_pag)}">
<meta property="og:description" content="{esc(descricao)}">
{og_url}
<meta name="theme-color" content="#0d6b3f">
<style>{CSS}</style>
{beacon}
</head>
<body>
<header>
<h1><a href="/">{esc(s['nome'])}</a></h1>
<p class="slogan">{esc(s['slogan'])}</p>
</header>
<main>
{corpo}
</main>
<footer>
<p>Agregador automático: exibimos apenas títulos, resumos curtos e o link para a fonte original.
Todo o conteúdo pertence aos respectivos veículos. <a href="/sobre.html">Sobre e fontes</a> ·
<a href="/feed.xml">RSS</a></p>
</footer>
{extra_js}
</body>
</html>
"""


def pagina_inicial(cfg: dict, itens: list[dict], atualizado: datetime) -> str:
    s = cfg["site"]
    tz = ZoneInfo(s["fuso"])
    fontes = sorted({i["fonte"] for i in itens})
    filtros = ""
    if len(fontes) > 1:
        botoes = ['<button type="button" data-filtro="todas" aria-pressed="true">Todas</button>']
        botoes += [f'<button type="button" data-filtro="{esc(slug(f))}" aria-pressed="false">{esc(f)}</button>' for f in fontes]
        filtros = '<nav class="filtros" aria-label="Filtrar por fonte">' + "".join(botoes) + "</nav>"

    nota = f'<div class="nota">{esc(s["nota_editor"])}</div>' if s.get("nota_editor") else ""

    blocos, dia_atual, aberto = [], None, False
    for i in itens:
        d = from_iso(i["data"]).astimezone(tz)
        if d.date() != dia_atual:
            if aberto:
                blocos.append("</section>")
            dia_atual, aberto = d.date(), True
            blocos.append(f'<section class="dia"><h2>{esc(rotulo_dia(d))}</h2>')
        resumo = f"<p>{esc(i['resumo'])}</p>" if i["resumo"] else ""
        blocos.append(
            f'<article class="item" data-fonte="{esc(slug(i["fonte"]))}">'
            f'<div class="meta"><span class="fonte">{esc(i["fonte"])}</span><span>·</span>'
            f'<time datetime="{esc(i["data"])}">{d:%H:%M}</time></div>'
            f'<h3><a href="{esc(i["link"])}" target="_blank" rel="noopener">{esc(i["titulo"])}</a></h3>'
            f"{resumo}"
            f'<a class="mais" href="{esc(i["link"])}" target="_blank" rel="noopener">Ler na íntegra em {esc(i["fonte"])} →</a>'
            "</article>"
        )
    if aberto:
        blocos.append("</section>")
    if not itens:
        blocos.append('<p class="nota">Ainda sem notícias. A primeira atualização automática acontece em instantes.</p>')

    atual = atualizado.astimezone(tz)
    corpo = (f'<p class="atual">Atualizado em {atual:%d/%m/%Y} às {atual:%H:%M} (horário de {esc(s["fuso"].split("/")[-1])})</p>'
             f"{nota}{filtros}{''.join(blocos)}")
    return moldura(cfg, f"{s['nome']} — {s['slogan']}", s["descricao"], "/", corpo,
                   f"<script>{JS_FILTRO}</script>" if filtros else "")


def pagina_sobre(cfg: dict) -> str:
    s = cfg["site"]
    fontes = "".join(
        f'<li><a href="{esc(f.get("site") or f["url"])}" target="_blank" rel="noopener">{esc(f["nome"])}</a></li>'
        for f in cfg["feeds"] if f.get("enabled", True))
    corpo = f"""<div class="pagina">
<h2>Sobre este site</h2>
<p>{esc(s['nome'])} é um painel automático de notícias. Um robô consulta, várias vezes ao dia, os feeds públicos (RSS)
dos veículos listados abaixo e mostra aqui somente o <strong>título</strong>, um <strong>resumo curto</strong> e o
<strong>link para a matéria original</strong>, sempre com o nome da fonte. O texto completo, as fotos e a reportagem
continuam no site de quem produziu.</p>
<h2>Fontes</h2>
<ul>{fontes}</ul>
<h2>Direitos autorais e remoção</h2>
<p>Todo o conteúdo pertence aos seus autores e veículos. Se você é responsável por uma das fontes e quer que seu
conteúdo deixe de aparecer, escreva para <a href="mailto:{esc(s['contato_email'])}">{esc(s['contato_email'])}</a>;
a fonte é removida na atualização seguinte.</p>
</div>"""
    return moldura(cfg, f"Sobre e fontes — {s['nome']}", f"Como funciona o {s['nome']} e de onde vêm as notícias.", "/sobre.html", corpo)


def pagina_404(cfg: dict) -> str:
    corpo = '<div class="pagina"><h2>Página não encontrada</h2><p><a href="/">Voltar para as notícias</a></p></div>'
    return moldura(cfg, f"Página não encontrada — {cfg['site']['nome']}", "Página não encontrada.", "/404.html", corpo)


def feed_rss(cfg: dict, itens: list[dict], atualizado: datetime) -> str:
    s = cfg["site"]
    base = base_url(cfg) or "."
    sites = {f["nome"]: f.get("site") or f["url"] for f in cfg["feeds"]}
    linhas = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
        f"<title>{xml_escape(s['nome'])}</title>",
        f"<link>{xml_escape(base + '/')}</link>",
        f"<description>{xml_escape(s['descricao'])}</description>",
        f"<language>{xml_escape(s['idioma'])}</language>",
        f"<lastBuildDate>{format_datetime(atualizado)}</lastBuildDate>",
        f'<atom:link href="{xml_escape(base)}/feed.xml" rel="self" type="application/rss+xml"/>',
    ]
    for i in itens[:50]:
        desc = i["resumo"] or i["titulo"]
        linhas += [
            "<item>",
            f"<title>{xml_escape(i['titulo'])}</title>",
            f"<link>{xml_escape(i['link'])}</link>",
            f'<guid isPermaLink="true">{xml_escape(i["link"])}</guid>',
            f"<pubDate>{format_datetime(from_iso(i['data']))}</pubDate>",
            f"<description>{xml_escape(desc)}</description>",
            f"<source url=\"{xml_escape(sites.get(i['fonte'], base))}\">{xml_escape(i['fonte'])}</source>",
            "</item>",
        ]
    linhas.append("</channel></rss>")
    return "\n".join(linhas) + "\n"


def sitemap(cfg: dict, atualizado: datetime) -> str:
    base = base_url(cfg)
    if not base:
        return ""
    d = atualizado.strftime("%Y-%m-%d")
    urls = "".join(f"<url><loc>{xml_escape(base + p)}</loc><lastmod>{d}</lastmod></url>" for p in ("/", "/sobre.html"))
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'


# --------------------------------------------------------------------------- principal

def escrever_se_mudou(caminho: Path, conteudo: str) -> bool:
    if caminho.exists() and caminho.read_text(encoding="utf-8") == conteudo:
        return False
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(conteudo, encoding="utf-8")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--data", default=str(ROOT / "data"))
    args = ap.parse_args()

    out, data_dir = Path(args.out), Path(args.data)
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    estado_path = data_dir / "items.json"
    estado = json.loads(estado_path.read_text(encoding="utf-8")) if estado_path.exists() else {}
    agora = datetime.now(timezone.utc).replace(microsecond=0)

    if cfg["site"]["dominio"] == PLACEHOLDER_DOMAIN:
        print("AVISO: 'dominio' ainda é o de exemplo em config.json (sem CNAME, canonical e sitemap).")

    novos, status = coletar(cfg, agora)
    for nome, st in status.items():
        print(("OK   " if st["ok"] else "FALHA"), nome, st.get("itens", st.get("erro", "")))
    if status and not any(s["ok"] for s in status.values()):
        print("Nenhum feed respondeu; mantendo o site como está.", file=sys.stderr)
        return 1

    itens = mesclar(estado.get("items", []), novos, cfg, agora)

    # só reescreve o site quando algo mudou (evita commit/deploy à toa)
    impressao = hashlib.sha1(json.dumps(
        {"v": BUILD_VERSION, "site": cfg["site"], "lim": cfg["limites"],
         "feeds": [f["nome"] for f in cfg["feeds"] if f.get("enabled", True)],
         "itens": [(i["id"], i["titulo"], i["resumo"], i["data"]) for i in itens]},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    mudou = impressao != estado.get("hash") or not (out / "index.html").exists()
    atualizado = from_iso(estado["atualizado_em"]) if estado.get("atualizado_em") and not mudou else agora

    if mudou:
        escrever_se_mudou(out / "index.html", pagina_inicial(cfg, itens, atualizado))
        escrever_se_mudou(out / "sobre.html", pagina_sobre(cfg))
        escrever_se_mudou(out / "404.html", pagina_404(cfg))
        escrever_se_mudou(out / "feed.xml", feed_rss(cfg, itens, atualizado))
        sm = sitemap(cfg, atualizado)
        if sm:
            escrever_se_mudou(out / "sitemap.xml", sm)
        base = base_url(cfg)
        robots = "User-agent: *\nAllow: /\n" + (f"Sitemap: {base}/sitemap.xml\n" if base else "")
        escrever_se_mudou(out / "robots.txt", robots)
        escrever_se_mudou(out / ".nojekyll", "")
        if base:
            escrever_se_mudou(out / "CNAME", cfg["site"]["dominio"] + "\n")
        estado = {"hash": impressao, "atualizado_em": iso(atualizado), "items": itens}
        escrever_se_mudou(estado_path, json.dumps(estado, ensure_ascii=False, indent=1) + "\n")
        print(f"Site atualizado: {len(itens)} itens.")
    else:
        print("Sem mudanças.")

    escrever_se_mudou(data_dir / "status.json", json.dumps(status, ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
