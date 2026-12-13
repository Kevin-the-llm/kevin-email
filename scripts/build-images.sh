#!/bin/sh
# Builds the mail service and the web app images. With --push it also
# pushes them, tagged with the version given, to the GitHub Container Registry.
#   scripts/build-images.sh 1.2.0          build only
#   scripts/build-images.sh 1.2.0 --push   build and push
# A push also lists each image as NAME@sha256:DIGEST in pushed-images.txt,
# for the release job that signs their build provenance.
set -e
cd "$(dirname "$0")/.."

version="$1"
push_flag="$2"
registry="ghcr.io/kevin-the-llm"

if [ -z "$version" ]; then
    echo "usage: $0 VERSION [--push]"
    exit 2
fi

# Adds the image just pushed, by its registry digest, to pushed-images.txt.
# printf is needed: a bare {{.Manifest.Digest}} makes buildx ignore --format.
record_digest() {
    digest=$(docker buildx imagetools inspect --format '{{printf "%s" .Manifest.Digest}}' "$1")
    echo "${1%:*}@$digest" >> pushed-images.txt
}

if [ "$push_flag" = "--push" ]; then
    rm -f pushed-images.txt
fi

build_image() {
    # $1 is the image name, $2 the Dockerfile, $3 the build context.
    image="$registry/$1:$version"
    echo "Building $image"
    # The source label links the package to this repo on GitHub.
    docker build --pull --tag "$image" --file "$2" \
        --label "org.opencontainers.image.source=https://github.com/kevin-the-llm/kevin-email" \
        --label "org.opencontainers.image.licenses=Apache-2.0" \
        "$3"
    if [ "$push_flag" = "--push" ]; then
        docker push "$image"
        record_digest "$image"
    fi
}

build_image kevin-mail server/Dockerfile server
build_image kevin-mail-web web/Dockerfile .
