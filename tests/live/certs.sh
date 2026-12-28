#!/usr/bin/env bash
# Makes throwaway keys for the test server. Nothing here is used outside these tests.
set -euo pipefail
cd "$(dirname "$0")"
rds=db.abc123.us-east-1.rds.amazonaws.com # no such server; test_rds.py asks for it
[ -f certs/other-pub.pem ] && openssl x509 -in certs/server-cert.pem -noout -text | grep -q "$rds" && exit
rm -rf certs && mkdir certs && cd certs
ca() { # NAME
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=adbc test $1" -keyout "$1-key.pem" -out "$1.pem" \
        -config <(printf '[req]\ndistinguished_name=dn\nx509_extensions=v3\n[dn]\n[v3]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n') 2>/dev/null
}
ca ca
ca other-ca
openssl req -newkey rsa:2048 -nodes -subj /CN=localhost -keyout server-key.pem -out server.csr 2>/dev/null
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca-key.pem -CAcreateserial -days 3650 -out server-cert.pem \
    -extfile <(printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1,DNS:'$rds'\nauthorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n') 2>/dev/null
openssl rsa -in other-ca-key.pem -pubout -out other-pub.pem 2>/dev/null
chmod 644 ./*.pem # the server runs as another user