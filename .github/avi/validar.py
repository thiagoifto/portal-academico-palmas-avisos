#!/usr/bin/env python3
"""AVI-ADM-R7: read-only shared validation for avisos.v1; no editorial authorization."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from calendar import monthrange
from pathlib import Path
from urllib.parse import urlsplit

REPO = "thiagoifto/portal-academico-palmas-avisos"
OWNER_ID = 307119144
ORIGEM = "Planilha oficial de avisos — GEAE Campus Palmas"
MAX_BYTES = 512 * 1024
TZ = timezone(timedelta(hours=-3))
SHA = re.compile(r"[0-9a-f]{40}")
DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?-03:00")
IDENT = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
HOSTS = {"www.ifto.edu.br", "ifto.edu.br", "portal.ifto.edu.br", "suap.ifto.edu.br", "moodle.ifto.edu.br", "si.ifto.edu.br"}
ROTAS = {"inicio","servicos","siae","calendario","processos","fluxos","documentos","faq","guia-estudante","cursos","curso","normas","calendario-academico","processos-seletivos","buscar","manual-geae","horarios","acessibilidade","contatos","avisos"}
REQUIRED = {"id","titulo","resumo","categoria","publico","inicio","fim","estado","prioridade","destaque","setor","criado_em","atualizado_em"}
OPTIONAL = {"texto","links","servicos","editais","contatos","divulgacao_antecipada","suspenso_em","motivo_suspensao"}
PROIBIDO = re.compile(r"[<>\x00-\x08\x0b-\x1f\x7f]|javascript:|data:", re.I)
FICTICIO = re.compile(r"\bteste\b|\[teste\]|fict[ií]ci|lorem", re.I)
PESSOAL = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b|\b\d{10,}\b")
EMAIL = re.compile(r"[A-Z0-9._%+-]+@([A-Z0-9.-]+\.[A-Z]{2,})", re.I)

class Invalid(ValueError): pass

def require(condition, code):
    if not condition:
        raise Invalid(code)

def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "JSON_CHAVE_DUPLICADA")
        result[key] = value
    return result

def reject_constant(_):
    raise Invalid("JSON_NUMERO_NAO_FINITO")

def parse(raw):
    require(isinstance(raw, bytes) and len(raw) <= MAX_BYTES, "JSON_TAMANHO")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject_constant)
        # Reject lone Unicode surrogates and values that cannot be canonically encoded.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (UnicodeError, ValueError, TypeError, RecursionError) as e:
        raise Invalid("JSON_INVALIDO") from e
    return value

def date(value):
    require(isinstance(value, str) and bool(DATA.fullmatch(value)), "DATA_FORMATO")
    try:
        return datetime.fromisoformat(value)
    except ValueError as e:
        raise Invalid("DATA_VALOR") from e

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

def digest(items):
    public = [{k:v for k,v in a.items() if k != "divulgacao_antecipada"} for a in items]
    return hashlib.sha256(canonical(public).encode("utf-8")).hexdigest()

def clean_text(value, lower, upper, code):
    require(isinstance(value, str) and value == value.strip() and lower <= len(value) <= upper, code)
    require(not PROIBIDO.search(value.replace("\n", " ")) and not FICTICIO.search(value)
            and not PESSOAL.search(value) and all(m.group(1).lower() == "ifto.edu.br" for m in EMAIL.finditer(value)), code + "_CONTEUDO")

def link_ok(value):
    if not isinstance(value, str) or not value or re.search(r"[\s\\<>\"'`\x00-\x1f\x7f]", value):
        return False
    if value.startswith("#"):
        return re.split(r"[/?]", value[1:])[0] in ROTAS
    if value.lower().startswith("mailto:"):
        return bool(re.fullmatch(r"mailto:[a-z0-9._%+-]+@ifto\.edu\.br", value, re.I))
    try:
        u = urlsplit(value)
        return (u.scheme == "https" and u.hostname in HOSTS and u.netloc.lower() == u.hostname
                and not u.username and not u.password and u.port is None)
    except ValueError:
        return False

def unique_strings(value, pattern, limit, code):
    require(isinstance(value, list) and len(value) <= limit, code)
    require(all(isinstance(x, str) and pattern.fullmatch(x) for x in value), code)
    require(len(value) == len(set(value)), code + "_DUPLICADO")

def before_year(value):
    y = value.year - 1
    return value.replace(year=y, day=min(value.day, monthrange(y,value.month)[1]))

def normal(value):
    s = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

def record(a, generated, now):
    require(isinstance(a, dict) and REQUIRED <= set(a) and set(a) <= REQUIRED | OPTIONAL, "AVISO_CAMPOS")
    require(isinstance(a["id"],str) and len(a["id"]) <= 80 and IDENT.fullmatch(a["id"]), "ID_INVALIDO")
    clean_text(a["titulo"],5,90,"TITULO")
    clean_text(a["resumo"],10,200,"RESUMO")
    if "texto" in a: clean_text(a["texto"],10,4000,"TEXTO")
    require(a["categoria"] in ("matricula","prazos","editais","atendimento","sistemas","institucional"),"CATEGORIA")
    unique_strings(a["publico"],re.compile(r"todos|emi|tecnico|superior|pos"),5,"PUBLICO")
    require(len(a["publico"])>0 and ("todos" not in a["publico"] or len(a["publico"])==1),"PUBLICO")
    require(a["estado"] in ("publicado","suspenso"),"ESTADO_PUBLICO")
    require(a["prioridade"] in ("normal","importante","urgente"),"PRIORIDADE")
    require(type(a["destaque"]) is bool,"DESTAQUE")
    require("divulgacao_antecipada" not in a or type(a["divulgacao_antecipada"]) is bool,"ANTECIPADA")
    start,end,created,updated = [date(a[k]) for k in ("inicio","fim","criado_em","atualizado_em")]
    require(start < end <= start + timedelta(days=366),"VIGENCIA")
    require(created <= updated <= generated + timedelta(minutes=5),"DATA_ATUALIZACAO")
    require(isinstance(a["setor"],str) and re.fullmatch(r"[A-Z][A-Z0-9]{1,15}",a["setor"]),"SETOR")
    if a["estado"] == "suspenso":
        susp = date(a.get("suspenso_em"))
        require(created <= susp <= generated + timedelta(minutes=5),"SUSPENSAO_DATA")
        clean_text(a.get("motivo_suspensao"),10,300,"SUSPENSAO_MOTIVO")
    else:
        require("suspenso_em" not in a and "motivo_suspensao" not in a,"SUSPENSAO_INDEVIDA")
        require(start <= generated or a.get("divulgacao_antecipada") is True,"AGENDADO_NAO_AUTORIZADO")
    links = a.get("links",[])
    require(isinstance(links,list) and len(links) <= 6,"LINKS")
    seen = set()
    for item in links:
        require(isinstance(item,dict) and set(item) == {"rotulo","href"},"LINK_CAMPOS")
        clean_text(item["rotulo"],2,60,"LINK_ROTULO")
        require(link_ok(item["href"]),"LINK_ENDERECO")
        require(item["href"] not in seen,"LINK_DUPLICADO")
        seen.add(item["href"])
    for field in ("servicos","editais","contatos"):
        unique_strings(a.get(field,[]),REF,300,"REFERENCIA_"+field.upper())

def validate(raw, now):
    d = parse(raw)
    require(isinstance(d,dict) and set(d)=={"versao","origem","gerado_em","hash","avisos"},"TOPO_CAMPOS")
    require(d["versao"]=="avisos.v1" and d["origem"]==ORIGEM,"TOPO_ORIGEM_VERSAO")
    generated = date(d["gerado_em"])
    require(generated <= now + timedelta(minutes=5),"GERADO_FUTURO")
    items = d["avisos"]
    require(isinstance(items,list) and len(items)<=300,"LISTA_AVISOS")
    ids = {}
    for a in items:
        record(a,generated,now)
        require(a["id"] not in ids,"ID_DUPLICADO")
        ids[a["id"]] = a
    require(isinstance(d["hash"],str) and re.fullmatch(r"[a-f0-9]{64}",d["hash"]) and digest(items)==d["hash"],"HASH_DIVERGENTE")
    active = [a for a in items if a["estado"]=="publicado"]
    for i,a in enumerate(active):
        for b in active[i+1:]:
            require(not (normal(a["titulo"])==normal(b["titulo"]) and date(a["inicio"])<date(b["fim"]) and date(b["inicio"])<date(a["fim"])),"TITULO_DUPLICADO")
    for key,limit in (("urgente",1),("destaque",3)):
        group = [a for a in active if a["prioridade"]=="urgente"] if key=="urgente" else [a for a in active if a["destaque"]]
        points = [(date(a["inicio"]),1) for a in group]+[(date(a["fim"]),-1) for a in group]
        count=0
        for _,delta in sorted(points):
            count += delta
            require(count<=limit,"LIMITE_"+key.upper())
    return d,ids

def transition(old_raw,new_raw,now):
    old,prev=validate(old_raw,now)
    new,cur=validate(new_raw,now)
    gen=date(new["gerado_em"])
    require(gen >= date(old["gerado_em"]),"GERADO_RETROCESSO")
    for id,a in prev.items():
        if id not in cur:
            expiry=date(a["suspenso_em"] if a["estado"]=="suspenso" else a["fim"])
            # 12 calendar months of retained history, at both file generation and actual validation.
            require(expiry <= before_year(min(gen,now)),"REGISTRO_REMOVIDO")
            continue
        b=cur[id]
        require(a["criado_em"]==b["criado_em"],"CRIACAO_ALTERADA")
        if canonical(a)!=canonical(b):
            require(date(b["atualizado_em"])>date(a["atualizado_em"]),"REVISAO_SEM_ATUALIZACAO")
    for id,b in cur.items():
        if id not in prev or canonical(prev[id])!=canonical(b):
            require(b["estado"]!="suspenso" or id in prev,"SUSPENSO_NOVO")
            require(b["estado"]!="publicado" or date(b["fim"])>now,"ALTERACAO_VENCIDA")
    return len(cur)

def git(*args):
    # Never execute scripts, filters, hooks or content from the proposed tree.
    return subprocess.check_output(["git","-c","core.hooksPath=/dev/null",*args],stderr=subprocess.DEVNULL)

def tree(sha):
    require(SHA.fullmatch(sha),"SHA_INVALIDO")
    result={}
    for row in git("ls-tree","-rz","--full-tree",sha).split(b"\0"):
        if not row: continue
        meta,name=row.split(b"\t",1)
        mode,kind,obj=meta.split(b" ")
        result[name]=(mode,kind,obj)
    return result

def validate_git(event_file,now):
    e=json.loads(Path(event_file).read_text(encoding="utf-8"))
    p=e["pull_request"]; base=p["base"]; head=p["head"]
    require(e["repository"]["full_name"]==REPO and base["repo"]["full_name"]==REPO and base["ref"]=="main","BASE_REPO")
    require(head["repo"] is not None and head["repo"]["full_name"]==REPO and p["user"]["id"]==OWNER_ID,"AUTOR_REPO")
    require(isinstance(head["ref"],str) and head["ref"].startswith("publicacao/"),"RAMO_NAO_EDITORIAL")
    b,h=base["sha"],head["sha"]
    require(SHA.fullmatch(b) and SHA.fullmatch(h) and b!=h,"SHA")
    parents=git("rev-list","--parents","-n","1",h).decode().split()
    require(parents==[h,b],"BASE_DESATUALIZADA_OU_PAIS")
    bt,ht=tree(b),tree(h)
    key=b"avisos.json"
    require(set(bt)==set(ht) and all(bt[k]==ht[k] for k in bt if k!=key),"ALTERACAO_FORA_AVISOS")
    require(key in bt and bt[key][:2]==ht[key][:2]==(b"100644",b"blob") and bt[key]!=ht[key],"AVISOS_ARQUIVO")
    for sha in (b,h):
        size=int(git("cat-file","-s",sha+":avisos.json"))
        require(size<=MAX_BYTES,"JSON_TAMANHO")
    return transition(git("show",b+":avisos.json"),git("show",h+":avisos.json"),now)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--base");p.add_argument("--head");p.add_argument("--event");p.add_argument("--at")
    a=p.parse_args()
    try:
        now=date(a.at) if a.at else datetime.now(TZ)
        if a.event:
            require(not (a.base or a.head or a.at),"MODO")
            result=validate_git(a.event,now)
        else:
            require(bool(a.base and a.head),"MODO")
            result=transition(Path(a.base).read_bytes(),Path(a.head).read_bytes(),now)
        print("PASS: validação real do contrato, integridade e transição; registros:",result)
        return 0
    except Invalid as exc:
        print("FAIL:",str(exc),file=sys.stderr)
        return 1
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,subprocess.SubprocessError):
        print("FAIL: entrada inválida ou leitura não comprovada.",file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
