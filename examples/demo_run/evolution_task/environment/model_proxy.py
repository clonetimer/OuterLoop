import socket, socketserver, threading
class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
            upstream.connect('/run/model-api/endpoint.sock')
            def copy(source, target):
                try:
                    while data := source.recv(65536): target.sendall(data)
                except OSError: pass
                finally:
                    try: target.shutdown(socket.SHUT_WR)
                    except OSError: pass
            sender=threading.Thread(target=copy,args=(self.request,upstream),daemon=True)
            sender.start()
            copy(upstream,self.request)
class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True
with Server(('127.0.0.1',8765),Relay) as server: server.serve_forever()
