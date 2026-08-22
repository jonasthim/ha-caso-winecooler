#!/bin/sh
CA=/etc/mosquitto/certs/broker.crt
mosquitto_sub -h 127.0.0.1 -p 8883 --cafile $CA --insecure -t 'caso/#' -v -W 6 2>&1 | while read topic payload; do
  # classify each message: JSON or not
  echo "$payload" | head -c 1 | grep -q '{' && kind=JSON || kind="NON-JSON"
  echo "  [$kind] topic=$topic  payload=$(echo "$payload" | head -c 60)"
done
