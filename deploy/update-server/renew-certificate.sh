#!/bin/sh
set -eu

certificate=/etc/letsencrypt/live/mmk.update.loneyclown.vip
if [ "${RENEWED_LINEAGE:-$certificate}" != "$certificate" ]; then
    exit 0
fi
destination=/opt/1panel/apps/openresty/openresty/www/sites/mmk.update.loneyclown.vip/ssl
install -d -m 700 "$destination"
install -m 644 "$certificate/fullchain.pem" "$destination/fullchain.pem.next"
install -m 600 "$certificate/privkey.pem" "$destination/privkey.pem.next"
mv "$destination/privkey.pem.next" "$destination/privkey.pem"
mv "$destination/fullchain.pem.next" "$destination/fullchain.pem"
docker exec 1Panel-openresty-RGyy nginx -t 2>&1
docker exec 1Panel-openresty-RGyy nginx -s reload 2>&1
