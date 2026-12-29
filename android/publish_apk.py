"""Publish an already signed APK, verifying the exact bytes before issuing a release proof."""
from pathlib import Path
import argparse,base64,hashlib,json,os,re,subprocess,tempfile
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from update_feed import APK,META,APP,MAX,encode,verify,require,read_release,trust
from android.build_apk import find_toolchain
from android.publish_ui import PRIVATE

def publish(source,directory,expected=None):
    source=Path(source);directory=Path(directory);directory.mkdir(exist_ok=True,parents=True)
    require(source.is_file() and not source.is_symlink() and 20000<source.stat().st_size<=MAX)
    cert,public=trust()
    j,b,_=find_toolchain()
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        apk=Path(temp)/APK;meta=Path(temp)/META
        data=source.read_bytes();require(len(data)<=MAX);apk.write_bytes(data)
        certs=subprocess.check_output([j/'bin/java.exe','-jar',b/'lib/apksigner.jar','verify','--verbose','--print-certs',apk],timeout=45).decode('utf8','replace')
        require(re.findall(r'Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]+)',certs)==[cert])
        require(re.search(r'Verified using v[23] scheme .*: true',certs))
        info=subprocess.check_output([b/'aapt2.exe','dump','badging',apk],timeout=25).decode('utf8','replace')
        m=re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'",info,re.M)
        require(m and m[1]==APP and "split='" not in m.string.splitlines()[0]);code=int(m[2]);name=m[3]
        if expected:require((name,code)==expected)
        digest=hashlib.sha256(data).hexdigest()
        old=directory/META
        if old.is_file():
            before=verify(json.loads(old.read_bytes()))
            if code<before['version_code'] or (code==before['version_code'] and digest!=before['sha256']):
                raise ValueError('Increase VERSION_CODE and VERSION_NAME before publishing a different APK')
            if code>before['version_code']:require(tuple(map(int,name.split('.')))>tuple(map(int,before['version_name'].split('.'))))
        message=encode(dict(app=APP,format=1,version_code=code,version_name=name,certificate=cert,size=len(data),sha256=digest,apk_path='/install/app.apk'))
        key=serialization.load_pem_private_key(PRIVATE.read_bytes(),password=None)
        public_der=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        require(base64.b64encode(public_der).decode('ascii')==public)
        b64=lambda raw:base64.b64encode(raw).decode('ascii')
        meta.write_bytes(encode(dict(message=b64(message),signature=b64(key.sign(message,ec.ECDSA(hashes.SHA256()))))))
        read_release(apk)
        os.replace(apk,directory/APK);os.replace(meta,directory/META)
        print('Published signed Android',name,'code',code,'at',directory)
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('apk',type=Path);parser.add_argument('directory',type=Path)
    args=parser.parse_args();publish(args.apk,args.directory)
