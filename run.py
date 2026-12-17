"""Local Nexora Drive launcher. Production WSGI entry point is app:app."""
import os
import sys
import webbrowser
from werkzeug.serving import make_server
from app import app

if __name__ == '__main__':
    host = os.environ.get('HOST') or '127.0.0.1'
    port = int(os.environ.get('PORT') or 5000)
    with make_server(host,port,app,threaded=True) as server:
        url = f'http://127.0.0.1:{server.server_port}'
        print(f'\nNexora Drive   {url}/\nAdmin panel    {url}/admin/login')
        print('Keep this window open. Press Ctrl+C to stop the local website.',flush=True)
        if '--open' in sys.argv and host in ('127.0.0.1','localhost','0.0.0.0'):
            webbrowser.open(url + '/')
        server.serve_forever()
