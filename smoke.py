"""Linux host networking, transient loopback-only lab. No live Docker endpoint for Hemodock."""
import contextlib, http.server, os, secrets, socket, subprocess as sp, sys, tempfile, threading, time
from pathlib import Path

ip='127.0.0.1'
def port():
    with socket.socket() as s:
        s.bind((ip,0)); return s.getsockname()[1]

def wait(p):
    for _ in range(100):
        try:
            with socket.create_connection((ip,p),.2):return
        except OSError:time.sleep(.05)
    raise RuntimeError(f'listener {p} not ready')

@contextlib.contextmanager
def proxy(root,up,image):
    p=port(); host=f'dock.test:{p}'
    cid=sp.check_output(['docker','run','--pull=never','-d','--network=host','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=64','--memory=96m','--user',f'{os.getuid()}:{os.getgid()}','--mount',f'type=bind,src={root}/tls,dst=/tls,readonly',image,ip,str(p),host,ip,str(up),'/tls/cert.pem','/tls/key.pem'],text=True).strip()
    try:
        wait(p);yield host
    finally:
        sp.run(['docker','rm','-f',cid],check=True,stdout=sp.DEVNULL)
        assert not sp.check_output(['docker','ps','-aq','--filter','id='+cid]).strip()

def call(tls,host,path,*args):
    out=sp.check_output(['curl','-q','--silent','--show-error','--max-time','8','--noproxy','*','--http1.1','--resolve',host+':'+ip,'--cacert',str(tls/'cert.pem'),'-w','%{http_code}',*args,'https://'+host+path])
    return int(out[-3:]),out[:-3]

class Echo(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(201);self.send_header('Content-Length',str(len(body)));self.end_headers()
        self.wfile.write(body);self.server.seen=(self.path,*(self.headers.get(h) for h in ['Host','Origin','X-Hemodock','Cookie']))

def smoke(image, dock=None):
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);tls=root/'tls';tls.mkdir(mode=0o700)
        sp.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=dock.test','-addext','subjectAltName=DNS:dock.test','-out',tls/'cert.pem','-keyout',tls/'key.pem'],check=True,stderr=sp.DEVNULL)
        with http.server.ThreadingHTTPServer((ip,0),Echo) as echo:
            threading.Thread(target=echo.serve_forever,daemon=True).start()
            with proxy(root,echo.server_port,image) as host:
                raw=os.urandom(65536);(root/'body').write_bytes(raw)
                route='/echo?a=one%20two'
                assert call(tls,host,route,'-H','Origin: https://'+host,'-H','X-Hemodock: 1','-H','Cookie: fixture=yes','--data-binary','@'+str(root/'body'))==(201,raw)
                echo.shutdown();assert echo.seen==(route,host,'https://'+host,'1','fixture=yes')
                print('PASS trusted HTTPS, binary POST, path, query, Host, Origin, custom header, cookie',flush=True)
        if dock:
            tok=secrets.token_hex(32);key=root/'token';key.write_text(tok+'\n');key.chmod(0o600)
            up=port()
            with proxy(root,up,image) as host:
                backend=sp.Popen([str(Path(dock).resolve()),'--socket',str(root/'no-docker.sock'),'--state',str(root/'state'),'serve','--bind',ip,'--port',str(up),'--token-file',str(key),'--allow-host',host,'--allow-host','dock.test'],cwd=root)
                try:
                    wait(up);assert call(tls,host,'/')[0]==200
                    assert call(tls,host,'/health')[0]==200
                    assert call(tls,host,'/api/job')[0]==401
                    print('PASS public Hemodock page, health and unauthenticated request refusal over HTTPS')
                finally:
                    backend.terminate();backend.wait(timeout=5)

if __name__ == "__main__":
    smoke(*sys.argv[1:])
