#!/bin/sh
cd "$(dirname "$0")" && exec java -jar target/sample-fep-server.jar --spring.profiles.active=institution
