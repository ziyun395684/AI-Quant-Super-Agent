#!/bin/sh
set -eu
[ "$#" -le 1 ]
mode=${1:-finish}
case "$mode" in
    finish|hold) ;;
    *) exit 12 ;;
esac
[ "$(cat /aqs-input/input_sample)" = 'approved synthetic input' ]
printf '%s\n' 'approved input read'
if (printf '%s\n' forbidden >> /aqs-input/input_sample); then
    printf '%s\n' 'approved input was writable' >&2
    exit 10
fi
if (printf '%s\n' forbidden > /aqs-input/extra); then
    printf '%s\n' 'approved input directory was writable' >&2
    exit 11
fi
printf '%s\n' 'input writes denied'
[ ! -e /aqs-input/input_private ]
[ ! -e /aqs-output/output_peer ]
[ ! -e /aqs-peer ]
[ ! -e /var/run/docker.sock ]
printf 'fixture-result\n' > /aqs-output/output_result
printf '%s\n' 'fixture output written'
if [ "$mode" = hold ]; then
    exec sleep 20
fi
