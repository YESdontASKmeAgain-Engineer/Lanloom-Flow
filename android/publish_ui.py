"""Publish signed declarative UI revisions. Run from the project root with python -m android.publish_ui."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

BASE = Path(__file__).resolve().parent
PRIVATE = BASE / 'keystore/lanloom-ui-private.pem'
PUBLIC = BASE / 'app/src/main/java/com/lanloom/flow/UiTrust.java'
SOURCE = BASE / 'ui-source.json'
TARGET = BASE.parent / os.environ.get('LANLOOM_DELIVERY','deliver') / 'lanloom-ui.json'


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def openssl(*args, data=b''):
    exe = shutil.which('openssl') or (r'C:\Program Files\Git\usr\bin\openssl.exe' if os.name=='nt' and Path(r'C:\Program Files\Git\usr\bin\openssl.exe').is_file() else None)
    if not exe:
        raise RuntimeError('OpenSSL is required to sign UI releases')
    return subprocess.run([exe, *args], input=data, check=True, capture_output=True, timeout=25).stdout


def trust(init):
    if init:
        if PRIVATE.exists() or PUBLIC.exists() or TARGET.exists():
            raise RuntimeError('An existing UI identity cannot be reset by --init')
        PRIVATE.parent.mkdir(parents=True, exist_ok=True)
        with PRIVATE.open('xb') as f:
            f.write(openssl('genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256'))
    key = base64.b64encode(openssl('pkey','-in',str(PRIVATE),'-pubout','-outform','DER')).decode()
    java = 'package com.lanloom.flow;\n\nfinal class UiTrust {\n    static final String PUBLIC_KEY = "' + key + '";\n}\n'
    if init:
        with PUBLIC.open('x',encoding='utf-8') as f: f.write(java)
    if java != PUBLIC.read_text(encoding='utf-8'):
        raise RuntimeError('Signing identity does not match pinned UI public key')


def bundle(source, version, minimum=33):
    if set(source) != {'style','tools','labels'} or not (1 <= version <= 2147483647 and 33 <= minimum <= 2147483647):
        raise ValueError('Invalid version or section names')
    sections = {k:encode(v) for k,v in source.items()}
    if any(len(v)>8192 for v in sections.values()): raise ValueError('Section too large')
    digests = {k:hashlib.sha256(v).hexdigest() for k,v in sections.items()}
    message = encode({'app':'com.lanloom.flow.ui','format':1,'revision':version,'minimum':minimum,'sections':digests})
    signature = openssl('dgst','-sha256','-sign',str(PRIVATE),data=message)
    b64 = lambda b:base64.b64encode(b).decode('ascii')
    return {'manifest':{'message':b64(message),'signature':b64(signature)},'sections':{k:b64(v) for k,v in sections.items()}}


def publish(init=False, minimum=33):
    trust(init)
    source = json.loads(SOURCE.read_text(encoding='utf-8-sig'))
    if 'panels' in source['style']:minimum=max(minimum,42)
    version = 1
    if TARGET.exists():
        previous = json.loads(TARGET.read_bytes())
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import hashes,serialization
        key=serialization.load_pem_private_key(PRIVATE.read_bytes(),password=None).public_key()
        msg=base64.b64decode(previous['manifest']['message'],validate=True)
        key.verify(base64.b64decode(previous['manifest']['signature'],validate=True),msg,ec.ECDSA(hashes.SHA256()))
        old=json.loads(msg)
        if old.get('app')!='com.lanloom.flow.ui':raise ValueError('Invalid UI identity')
        version = old['revision']+1
        if old['minimum']==minimum and all(base64.b64decode(previous['sections'][k])==encode(v) for k,v in source.items()) and len(source)==3:
            print('UI revision',old['revision'],'unchanged');return
    data = bundle(source,version,minimum)
    TARGET.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as td:
        staged=Path(td)/TARGET.name
        staged.write_bytes(encode(data))
        from android.build_apk import find_toolchain
        j,_,_=find_toolchain()
        dep=BASE.parent/'.build/android-test/json.jar'
        if not dep.is_file():raise RuntimeError('Missing Android JSON test dependency')
        java=PUBLIC.parent
        subprocess.run([j/'bin/javac.exe','-encoding','UTF-8','-cp',dep,'-d',td,PUBLIC,java/'UiBundle.java',BASE/'CheckUi.java'],check=True,timeout=30)
        subprocess.run([j/'bin/java.exe','-cp',os.pathsep.join((td,str(dep))),'com.lanloom.flow.CheckUi',staged],check=True,timeout=10)
        os.replace(staged,TARGET)
    print('Signed UI revision', version, '->',TARGET)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--init',action='store_true')
    p.add_argument('--minimum',type=int,default=33)
    a=p.parse_args()
    publish(a.init,a.minimum)
