#!/bin/sh
exec /usr/bin/security find-generic-password \
    -a "$(id -un)" -s homelab-raspberry-ansible-vault -w
