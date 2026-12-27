import datetime
import http.client
import ipaddress
import json
import re
import ssl
import tempfile
import threading
import unittest
from urllib.parse import urlsplit
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from neuroos.identity import IdentityStore
from neuroos.server import make_server
from neuroos.vault import Vault,create_key

def certificate(root):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"127.0.0.1")])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(days=1))
           .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),False)
           .sign(key,hashes.SHA256()))
    cert_path=root/"cert.pem";key_path=root/"key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    return cert_path,key_path

class IdentityTests(unittest.TestCase):
    def test_tls_tenants_roles_and_revocation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);identity=IdentityStore(root,"https://127.0.0.1")
            a=identity.provision("alice","correct horse alice","admin")
            b=identity.provision("bobby","correct horse bobby")
            cert,key=certificate(root)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key);tls.minimum_version=ssl.TLSVersion.TLSv1_2
            server,_=make_server(0,":memory:",identity=identity,tls_context=tls)
            port=server.server_port;identity.origin=f"https://127.0.0.1:{port}";identity.host=f"127.0.0.1:{port}"
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def req(method,path,data=None,cookie=None,token=None,origin=None,bearer=None):
                conn=http.client.HTTPSConnection("127.0.0.1",port,timeout=8,context=ssl.create_default_context(cafile=str(cert)))
                headers={"Origin":origin or identity.origin,"Content-Type":"application/json"}
                if cookie:headers["Cookie"]=cookie
                if token:headers["X-NeuroOS-Token"]=token
                if bearer:headers["Authorization"]="Bearer "+bearer
                try:
                    conn.request(method,path,json.dumps(data) if data is not None else None,headers);r=conn.getresponse()
                    return r.status,r.read(),dict(r.getheaders())
                finally:conn.close()
            def login(name,password):
                code,_,headers=req("POST","/api/login",{"username":name,"password":password})
                self.assertEqual(code,200);self.assertIn("HttpOnly",headers["Set-Cookie"]);self.assertIn("Secure",headers["Set-Cookie"])
                cookie=headers["Set-Cookie"].split(";")[0]
                html=req("GET","/",cookie=cookie)[1]
                token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
                return cookie,token
            try:
                self.assertIn(b"Sign in",req("GET","/")[1])
                self.assertEqual(req("GET","/api/work/jobs")[0],401)
                self.assertEqual(req("POST","/api/login",{"username":"alice","password":"wrong"})[0],401)
                c1,t1=login("alice","correct horse alice");c2,t2=login("bobby","correct horse bobby")
                self.assertNotEqual(t1,t2)
                self.assertEqual(req("GET","/api/admin/health",cookie=c1)[0],200)
                self.assertEqual(req("GET","/api/admin/health",cookie=c2)[0],403)
                self.assertEqual(req("GET","/api/state",cookie=c1)[0],404)
                payload={"goal":"Alice's private goal","effort":"medium","approve_writes":False}
                self.assertEqual(req("POST","/api/work/jobs",payload,c1,t1,"https://evil.example")[0],403)
                self.assertEqual(req("POST","/api/work/jobs",payload,c1,t2)[0],403)
                code,body,_=req("POST","/api/work/jobs",payload,c1,t1)
                self.assertEqual(code,201);job=json.loads(body)["id"]
                self.assertEqual(req("GET","/api/work/jobs/"+job,cookie=c2,token=t2)[0],400)
                self.assertEqual(json.loads(req("GET","/api/work/jobs",cookie=c2,token=t2)[1])["jobs"],[])
                code,body,_=req("POST","/api/work/agents",{"name":"Events","instructions":"Review tasks"},c1,t1)
                self.assertEqual(code,200);agent=json.loads(body)["id"]
                code,body,_=req("POST","/api/work/triggers",{"agent_id":agent,"goal":"event job","effort":"medium"},c1,t1)
                self.assertEqual(code,201);trigger=json.loads(body);path=urlsplit(trigger["url"]).path
                self.assertEqual(req("POST",path,{"event_id":"one"},bearer="wrong")[0],403)
                code,body,_=req("POST",path,{"event_id":"one"},bearer=trigger["token"])
                self.assertEqual(code,202);event_job=json.loads(body)["job_id"]
                self.assertEqual(json.loads(req("POST",path,{"event_id":"one"},bearer=trigger["token"])[1]),{"job_id":event_job,"duplicate":True})
                self.assertEqual(req("POST",path,{"event_id":"two"},bearer=trigger["token"])[0],409)
                self.assertEqual(req("POST","/api/work/triggers/"+trigger["id"]+"/delete",{},c1,t1)[0],200)
                self.assertEqual(req("POST",path,{"event_id":"three"},bearer=trigger["token"])[0],403)
                self.assertEqual(req("POST","/api/work/jobs/"+job+"/cancel",{},c1,t1)[0],200)
                notes=json.loads(req("GET","/api/work/notifications",cookie=c1,token=t1)[1])
                self.assertEqual(notes["unread"],1)
                self.assertEqual(notes["items"][0]["job_id"],job)
                self.assertEqual(json.loads(req("GET","/api/work/notifications",cookie=c2,token=t2)[1])["items"],[])
                self.assertEqual(req("POST","/api/work/notifications/read",{"seq":notes["items"][0]["seq"],"through":False},c2,t2)[0],400)
                self.assertEqual(json.loads(req("POST","/api/work/notifications/read",{"seq":notes["items"][0]["seq"],"through":False},c1,t1)[1])["unread"],0)
                self.assertEqual(req("POST","/api/logout",{},c1,t1)[0],200)
                self.assertEqual(req("GET","/api/work/jobs",cookie=c1,token=t1)[0],401)
                identity.set_enabled("bobby",False)
                self.assertEqual(req("GET","/api/work/jobs",cookie=c2,token=t2)[0],401)
                self.assertEqual(identity.workspace(a)[0].get(job)["goal"],payload["goal"])
                self.assertEqual(identity.workspace(b)[0].list(),[])
            finally:server.shutdown();server.server_close();thread.join()
    def test_vault_encryption_pop_and_compare(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);key=root/"key";create_key(key)
            vault=Vault(root,key);token={"token":"SECRET_123456789","refresh":"refresh-secret"}
            vault.save("google",token)
            self.assertEqual(vault.read("google"),token)
            self.assertNotIn(b"SECRET_123456789",vault.path.read_bytes())
            self.assertFalse(vault.replace_if_current("google",{},{"new":1}))
            self.assertTrue(vault.replace_if_current("google",token,{"new":1}))
            self.assertEqual(vault.pop("google"),{"new":1});self.assertIsNone(vault.pop("google"))
            vault.save("google",token);wrong=root/"wrong";create_key(wrong)
            with self.assertRaises(Exception):Vault(root,wrong).read("google")
