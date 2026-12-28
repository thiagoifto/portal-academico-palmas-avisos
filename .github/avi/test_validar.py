"""Synthetic cases; no production writes, no network."""
import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta
import validar as v

NOW = datetime(2026,12,27,22,0,tzinfo=v.TZ)
def iso(t): return t.isoformat(timespec="seconds")
def notice(id="aviso-exemplo-01"):
    return dict(id=id,titulo="Matrículas do curso Alfa",resumo="Orientações para estudantes do Campus Palmas.",categoria="matricula",publico=["superior"],inicio=iso(NOW-timedelta(days=1)),fim=iso(NOW+timedelta(days=8)),estado="publicado",prioridade="normal",destaque=False,setor="GEAE",criado_em=iso(NOW-timedelta(days=1)),atualizado_em=iso(NOW-timedelta(hours=1)),links=[dict(rotulo="Fonte oficial",href="https://www.ifto.edu.br/palmas")])
def pack(items,gen=NOW):
    return json.dumps(dict(versao="avisos.v1",origem=v.ORIGEM,gerado_em=iso(gen),hash=v.digest(items),avisos=items),ensure_ascii=False).encode()
def changed(a,**kwargs):
    z=copy.deepcopy(a);z.update(kwargs);return z
class Validation(unittest.TestCase):
    def setUp(self): self.a=notice();self.old=pack([self.a])
    def invalid(self,items,code,gen=NOW):
        with self.assertRaisesRegex(v.Invalid,code): v.validate(pack(items,gen),NOW)
    def trans_invalid(self,items,code):
        with self.assertRaisesRegex(v.Invalid,code): v.transition(self.old,pack(items),NOW)
    def test_valid(self): self.assertEqual(v.validate(self.old,NOW)[1][self.a["id"]],self.a)
    def test_add(self): self.assertEqual(v.transition(self.old,pack([self.a,changed(self.a,id="aviso-exemplo-02",titulo="Outra orientação acadêmica")]),NOW),2)
    def test_revision(self): self.assertEqual(v.transition(self.old,pack([changed(self.a,titulo="Matrículas do curso Beta",atualizado_em=iso(NOW))]),NOW),1)
    def test_suspension(self): self.assertEqual(v.transition(self.old,pack([changed(self.a,estado="suspenso",suspenso_em=iso(NOW),motivo_suspensao="Encerramento por decisão editorial.",atualizado_em=iso(NOW))]),NOW),1)
    def test_duplicate_id(self): self.invalid([self.a,self.a],"ID_DUPLICADO")
    def test_duplicate_title(self): self.invalid([self.a,changed(self.a,id="outro")],"TITULO_DUPLICADO")
    def test_unknown_field(self): self.invalid([changed(self.a,segredo="x")],"AVISO_CAMPOS")
    def test_missing_field(self):
        a=copy.deepcopy(self.a);a.pop("titulo");self.invalid([a],"AVISO_CAMPOS")
    def test_rascunho(self): self.invalid([changed(self.a,estado="rascunho")],"ESTADO_PUBLICO")
    def test_bad_hash(self):
        a=json.loads(self.old);a["hash"]="f"*64
        with self.assertRaisesRegex(v.Invalid,"HASH_DIVERGENTE"):v.validate(json.dumps(a).encode(),NOW)
    def test_bad_json(self):
        for raw in (b'{"hash":1,"hash":2}',b'{"x":NaN}',b'\xff',b'null'):
            with self.subTest(raw=raw),self.assertRaises(v.Invalid):v.validate(raw,NOW)
    def test_invalid_dates(self): self.invalid([changed(self.a,fim=iso(NOW-timedelta(days=2)))],"VIGENCIA")
    def test_wrong_timezone(self): self.invalid([changed(self.a,inicio="2026-12-20T00:00:00Z")],"DATA_FORMATO")
    def test_future_no_permission(self): self.invalid([changed(self.a,inicio=iso(NOW+timedelta(days=1)))],"AGENDADO")
    def test_future_flag(self): self.assertEqual(len(v.validate(pack([changed(self.a,inicio=iso(NOW+timedelta(days=1)),divulgacao_antecipada=True)]),NOW)[1]),1)
    def test_urls(self):
        for s in ("https://ifto.edu.br.evil.example","https://ifto.edu.br@evil.example","http://ifto.edu.br","https://ifto.edu.br:444","javascript:alert(1)","//evil.example","#opencustom"):
            with self.subTest(s=s): self.invalid([changed(self.a,links=[dict(rotulo="Fonte oficial",href=s)])],"LINK_ENDERECO")
    def test_bad_text(self): self.invalid([changed(self.a,resumo="CPF 123.456.789-01 acesso indevido")],"RESUMO_CONTEUDO")
    def test_preserve_history(self): self.trans_invalid([],"REGISTRO_REMOVIDO")
    def test_purge_12_months(self):
        a=changed(self.a,inicio=iso(NOW-timedelta(days=450)),fim=iso(NOW-timedelta(days=400)),criado_em=iso(NOW-timedelta(days=450)),atualizado_em=iso(NOW-timedelta(days=450)))
        self.assertEqual(v.transition(pack([a]),pack([]),NOW),0)
    def test_revision_no_update(self): self.trans_invalid([changed(self.a,titulo="Curso Beta matrícula")],"REVISAO_SEM_ATUALIZACAO")
    def test_changed_creation(self): self.trans_invalid([changed(self.a,criado_em=iso(NOW-timedelta(days=2)),atualizado_em=iso(NOW))],"CRIACAO_ALTERADA")
    def test_expired_add(self):
        z=changed(self.a,id="aviso-02",titulo="Outra orientação",inicio=iso(NOW-timedelta(days=3)),fim=iso(NOW-timedelta(days=1)))
        self.trans_invalid([self.a,z],"ALTERACAO_VENCIDA")
    def test_urgent_overlapping(self): self.invalid([changed(self.a,prioridade="urgente"),changed(self.a,id="aviso-02",titulo="Outro assunto",prioridade="urgente")],"LIMITE_URGENTE")
    def test_reference_duplicate(self): self.invalid([changed(self.a,editais=["edital-1","edital-1"])],"REFERENCIA_EDITAIS_DUPLICADO")
    def test_generated_retrogression(self):
        with self.assertRaisesRegex(v.Invalid,"GERADO_RETROCESSO"):v.transition(self.old,pack([self.a],NOW-timedelta(minutes=1)),NOW)
class GitFixture(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cwd=os.getcwd();os.chdir(self.tmp.name);self.addCleanup(os.chdir,self.cwd)
        self.run_git("init","-q","-b","main");self.run_git("config","user.name","Synthetic unit test");self.run_git("config","user.email","test@example.invalid")
        Path("avisos.json").write_bytes(pack([notice()]));Path("README").write_text("unchanged");self.commit("base")
        self.base=self.sha();self.run_git("checkout","-qb","publicacao/exemplo")
        Path("avisos.json").write_bytes(pack([notice(),changed(notice(),id="aviso-02",titulo="Outra orientação")]))
        self.commit("candidate");self.head=self.sha()
    def run_git(self,*args):return subprocess.check_output(["git",*args],stderr=subprocess.DEVNULL).decode().strip()
    def commit(self,msg):self.run_git("add",".");self.run_git("commit","-qm",msg)
    def sha(self):return self.run_git("rev-parse","HEAD")
    def event(self,base=None,head=None,repo=v.REPO,owner=v.OWNER_ID,ref="publicacao/exemplo"):
        p=Path(self.tmp.name).parent/(Path(self.tmp.name).name+".event.json")
        self.addCleanup(p.unlink,missing_ok=True)
        p.write_text(json.dumps(dict(repository=dict(full_name=v.REPO),pull_request=dict(user=dict(id=owner),base=dict(repo=dict(full_name=v.REPO),ref="main",sha=base or self.base),head=dict(repo=dict(full_name=repo),ref=ref,sha=head or self.head)))))
        return p
    def test_real_git_valid(self):self.assertEqual(v.validate_git(self.event(),NOW),2)
    def test_unrelated_file(self):
        self.run_git("reset","--hard",self.base);Path("README").write_text("changed");Path("avisos.json").write_bytes(pack([]));self.commit("wrong")
        with self.assertRaisesRegex(v.Invalid,"ALTERACAO_FORA_AVISOS"):v.validate_git(self.event(head=self.sha()),NOW)
    def test_stale_parent(self):
        self.run_git("checkout","-q","main");Path("README").write_text("later");self.commit("later")
        with self.assertRaisesRegex(v.Invalid,"BASE_DESATUALIZADA"):v.validate_git(self.event(base=self.sha()),NOW)
    def test_foreign_repo(self):
        with self.assertRaisesRegex(v.Invalid,"AUTOR_REPO"): v.validate_git(self.event(repo="other/repo"),NOW)
    def test_foreign_author(self):
        with self.assertRaisesRegex(v.Invalid,"AUTOR_REPO"): v.validate_git(self.event(owner=900),NOW)
    def test_wrong_branch(self):
        with self.assertRaisesRegex(v.Invalid,"RAMO_NAO_EDITORIAL"):v.validate_git(self.event(ref="work/test"),NOW)
    def test_file_symlink(self):
        self.run_git("reset","--hard",self.base);Path("avisos.json").unlink();Path("avisos.json").symlink_to("README");self.commit("symlink")
        with self.assertRaisesRegex(v.Invalid,"AVISOS_ARQUIVO"):v.validate_git(self.event(head=self.sha()),NOW)
if __name__=="__main__": unittest.main(verbosity=2)
