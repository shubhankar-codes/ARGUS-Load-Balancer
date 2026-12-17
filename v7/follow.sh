set -eu
while [ ! -s /pool/backends ]; do sleep .2; done
cp /pool/backends /tmp/active
nginx -g 'daemon off;' &
master=$!
trap 'kill -QUIT "$master"; wait "$master"; exit' TERM INT
while kill -0 "$master" 2>/dev/null; do
  sleep .2
  if ! cmp -s /pool/backends /tmp/active; then
    cp /pool/backends /tmp/active.next
    mv /tmp/active.next /tmp/active
    nginx -s reload
  fi
done
wait "$master"
