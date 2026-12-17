#!/usr/bin/env bash
# Download a stable release bundle, verify it, then use its portable installer.
main() {
set -euo pipefail
export LC_ALL=C

fail() { printf 'Installation fehlgeschlagen: %s\n' "$1" >&2; exit 1; }
usage() {
    cat <<'HELP'
Aufruf: bash install.sh [--version vX.Y.Z] [--dir DIR] [--https DOMAIN | --proxy DOMAIN] [--port PORT]
                       [--offline-bundle DIR] [--force]
Standard: neueste stabile Version, ./verwalino, HTTP auf 127.0.0.1:18080.
Voraussetzungen: Bash, Docker mit Compose ab 2.24 und erreichbarem Daemon,
OpenSSL, curl oder wget sowie sha256sum oder shasum.
Cosign ist optional und prüft die Signatur.
--https verwendet den mitgelieferten Caddy für TLS.
--proxy erwartet einen eigenen Reverse-Proxy, der TLS übernimmt.
--offline-bundle liest Release-Dateien direkt aus DIR und benötigt --version.
  Der Installer lädt dabei keine Release-Dateien herunter. „start“ benötigt
  weiterhin Zugriff auf die Registry, um Images zu laden. Legen Sie für die
  lokale Prüfung mit Cosign eine vertrauenswürdige trusted_root.json in DIR ab.
--force wiederholt die Installation desselben Images mit der vorhandenen
  Konfiguration. Lassen Sie dabei --https, --proxy und --port weg.
  In einem nicht leeren DIR ohne .env.selfhost erlaubt --force das Ersetzen von Dateien.
Der Installer führt „init“, dann das verfügbare „doctor“ und bei Erfolg „start“ aus.
Er schreibt Installationsdateien nur in DIR und erhält eine vorhandene .env.selfhost.
Die Einrichtungsadresse und der Token erscheinen im Terminal. Halten Sie diese Ausgabe geheim.
HELP
}

version='' directory=./verwalino offline='' force=0
https='' proxy='' port='' stage=''
while [[ "$#" -gt 0 ]]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --force) force=1; shift ;;
        --version|--dir|--https|--proxy|--port|--offline-bundle)
            [[ "$#" -ge 2 && -n "$2" && "$2" != --* ]] || fail "Für $1 fehlt ein Wert."
            case "$1" in
                --version) version="$2" ;;
                --dir) directory="$2" ;;
                --https) https="$2" ;;
                --proxy) proxy="$2" ;;
                --port) port="$2" ;;
                --offline-bundle) offline="$2" ;;
            esac
            shift 2 ;;
        *) fail "Unbekannte Option: $1. Siehe --help." ;;
    esac
done
[[ -z "$https" || -z "$proxy" ]] || fail 'Die Optionen --https und --proxy schließen sich gegenseitig aus.'
[[ -z "$offline" || -n "$version" ]] || fail 'Geben Sie für --offline-bundle auch --version vX.Y.Z an.'
stable_version() { [[ "$1" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; }
[[ -z "$version" ]] || stable_version "$version" || fail 'Geben Sie eine stabile Version im Format vX.Y.Z an. Vorabversionen und führende Nullen sind nicht erlaubt.'

# Resolve paths before changing directory. Never inherit an external config path.
[[ "$directory" = /* ]] || directory="$PWD/$directory"
[[ -z "$offline" || "$offline" = /* ]] || offline="$PWD/$offline"
[[ ! -L "$directory" ]] || fail 'Das Installationsverzeichnis darf kein symbolischer Link sein.'
export VERWALINO_CONFIG="$directory/.env.selfhost"
[[ ! -L "$VERWALINO_CONFIG" ]] || fail 'Die Konfigurationsdatei darf kein symbolischer Link sein.'
if [[ -e "$VERWALINO_CONFIG" ]]; then
    [[ "$force" = 1 ]] || fail 'Die Konfiguration ist bereits vorhanden. Verwenden Sie --force, um die Installation derselben Version zu wiederholen, ohne die Konfiguration zu ändern.'
    [[ -z "$https" && -z "$proxy" && -z "$port" ]] || fail 'Mit --force können Sie die Konfiguration einer vorhandenen Installation nicht ändern.'
fi
for path in scripts infra infra/db install.sh scripts/self-host.sh infra/docker-compose.yml \
            infra/Caddyfile infra/db/prod-init.sh env.example IMAGE_DIGEST SHA256SUMS SHA256SUMS.sigstore.json; do
    [[ ! -L "$directory/$path" ]] || fail "Das Ziel $path ist ein symbolischer Link. Die Installation wurde abgebrochen."
done

if [[ -d "$directory" && ! -e "$VERWALINO_CONFIG" && "$force" != 1 ]]; then
    for path in "$directory"/* "$directory"/.[!.]* "$directory"/..?*; do
        [[ ! -e "$path" && ! -L "$path" ]] \
            || fail 'Das Installationsverzeichnis ist nicht leer. Verwenden Sie --force, um die Installationsdateien zu ersetzen.'
    done
fi

command -v docker >/dev/null || fail 'Docker mit Compose ab Version 2.24 ist erforderlich.'
compose_version=$(docker compose version --short 2>/dev/null) || fail 'Docker Compose ab Version 2.24 ist erforderlich.'
# Same rule as doctor_version_at_least in scripts/self-host.sh, which is not downloaded yet.
[[ "$compose_version" =~ ^v?([0-9]+)\.([0-9]+)(\.|$) ]] \
    && (( 10#${BASH_REMATCH[1]} > 2 || (10#${BASH_REMATCH[1]} == 2 && 10#${BASH_REMATCH[2]} >= 24) )) \
    || fail 'Docker Compose ab Version 2.24 ist erforderlich.'
docker info >/dev/null 2>&1 || fail 'Der Docker-Daemon ist nicht erreichbar. Starten Sie Docker und prüfen Sie Ihre Zugriffsrechte.'
command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um Passwörter und Schlüssel für die Installation zu erzeugen.'
if command -v curl >/dev/null; then downloader=curl
elif command -v wget >/dev/null; then downloader=wget
else fail 'Installieren Sie curl oder wget, um die Release-Dateien herunterzuladen.'
fi
if command -v sha256sum >/dev/null; then checksum=sha256sum
elif command -v shasum >/dev/null; then checksum=shasum
else fail 'Installieren Sie sha256sum oder shasum, um die Prüfsummen der Release-Dateien zu überprüfen.'
fi

download() {
    if [[ "$downloader" = curl ]]; then
        curl -fsSL --proto '=https' --proto-redir '=https' -o "$2" "$1" || fail "Der Download ist fehlgeschlagen: $1."
    else
        wget --https-only -q -O "$2" "$1" || fail "Der Download ist fehlgeschlagen: $1."
    fi
}
cleanup() { [[ -z "$stage" ]] || rm -rf "$stage"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
umask 077
mkdir -p "$directory"
stage=$(mktemp -d "$directory/.install.XXXXXX")

if [[ -z "$version" ]]; then
    download 'https://api.github.com/repos/itskeKs/verwalino/releases/latest' "$stage/latest.json"
    version=$(sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$stage/latest.json")
    if grep -Eq '"prerelease"[[:space:]]*:[[:space:]]*true' "$stage/latest.json"; then
        fail 'Die API hat keine stabile Version zurückgegeben.'
    fi
    stable_version "$version" || fail 'Die API hat keine stabile Version im Format vX.Y.Z zurückgegeben.'
fi
printf 'Verwalino %s wird in %s installiert.\n' "$version" "$directory"

# GitHub assets are flat; the verified files are arranged for self-host.sh below.
payload=(install.sh self-host.sh docker-compose.yml Caddyfile prod-init.sh env.example IMAGE_DIGEST)
assets=("${payload[@]}" SHA256SUMS SHA256SUMS.sigstore.json)
for file in "${assets[@]}"; do
    if [[ -n "$offline" ]]; then
        [[ -f "$offline/$file" && ! -L "$offline/$file" ]] || fail "Im Paket fehlt eine reguläre Datei: $file."
        cp "$offline/$file" "$stage/$file"
    else
        download "https://github.com/itskeKs/verwalino/releases/download/$version/$file" "$stage/$file"
    fi
done

identity="https://github.com/itskeKs/verwalino/.github/workflows/release-image.yaml@refs/tags/$version"
issuer=https://token.actions.githubusercontent.com
if command -v cosign >/dev/null; then
    verify_args=(verify-blob --bundle "$stage/SHA256SUMS.sigstore.json"
        --certificate-identity "$identity" --certificate-oidc-issuer "$issuer")
    if [[ -n "$offline" ]]; then
        [[ -f "$offline/trusted_root.json" && ! -L "$offline/trusted_root.json" ]] \
            || fail 'Für die Offline-Prüfung mit Cosign muss eine vertrauenswürdige trusted_root.json aus einer unabhängigen Quelle im Paketverzeichnis liegen.'
        cp "$offline/trusted_root.json" "$stage/trusted_root.json"
        verify_args+=(--trusted-root "$stage/trusted_root.json")
    fi
    TUF_ROOT="$stage/.sigstore" cosign "${verify_args[@]}" "$stage/SHA256SUMS" \
        || fail 'Die Signatur der Prüfsummendatei konnte nicht bestätigt werden.'
else
    printf 'Cosign ist nicht installiert. Die Signatur der Prüfsummendatei wurde nicht überprüft. Die Signaturprüfung ist optional. Die Installation wird fortgesetzt.\n'
    printf 'Wenn Sie die Signatur prüfen möchten, installieren Sie Cosign und führen Sie den folgenden Befehl aus. Bei einem heruntergeladenen Paket können Sie das vor der Ausführung tun.\n'
    printf 'cosign verify-blob --bundle %q --certificate-identity %q --certificate-oidc-issuer %q %q\n' \
        "$directory/SHA256SUMS.sigstore.json" "$identity" "$issuer" "$directory/SHA256SUMS"
fi

# Do not let an incomplete manifest, duplicate entry or foreign path skip a file.
seen='|' count=0
while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^([a-f0-9]{64})[[:space:]][\ *]([a-zA-Z0-9._-]+)$ ]] || fail 'Ungültiger Prüfsummeneintrag.'
    expected="${BASH_REMATCH[1]}" file="${BASH_REMATCH[2]}"
    case "$file" in
        install.sh|self-host.sh|docker-compose.yml|Caddyfile|prod-init.sh|env.example|IMAGE_DIGEST) ;;
        *) fail "Unerwartete Datei in der Prüfsummenliste: $file." ;;
    esac
    [[ "$seen" != *"|$file|"* ]] || fail "Doppelter Prüfsummeneintrag: $file."
    seen="$seen$file|"
    count=$((count + 1))
    if [[ "$checksum" = sha256sum ]]; then actual=$(sha256sum "$stage/$file")
    else actual=$(shasum -a 256 "$stage/$file")
    fi
    [[ "${actual%% *}" = "$expected" ]] || fail "Die Prüfsumme stimmt nicht überein: $file."
done < "$stage/SHA256SUMS"
[[ "$count" = "${#payload[@]}" ]] || fail 'Die Prüfsummenliste enthält nicht alle Release-Dateien.'
printf 'Alle %s Prüfsummen der Release-Dateien wurden überprüft.\n' "$count"

digest=$(cat "$stage/IMAGE_DIGEST")
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || fail 'IMAGE_DIGEST muss genau einen SHA-256-Digest des Image-Index enthalten.'
image="ghcr.io/itskeks/verwalino@$digest"
if [[ -e "$VERWALINO_CONFIG" ]]; then
    saved_image=$(sed -n 's/^VERWALINO_IMAGE=//p' "$VERWALINO_CONFIG")
    [[ "$saved_image" = "$image" ]] || fail 'Mit --force können Sie das konfigurierte Image nicht ändern. Geben Sie die ursprüngliche Version mit --version an.'
fi

mkdir -p "$directory/scripts" "$directory/infra/db"
chmod 755 "$stage/install.sh" "$stage/self-host.sh" "$stage/prod-init.sh"
mv "$stage/self-host.sh" "$directory/scripts/self-host.sh"
mv "$stage/docker-compose.yml" "$directory/infra/docker-compose.yml"
mv "$stage/Caddyfile" "$directory/infra/Caddyfile"
mv "$stage/prod-init.sh" "$directory/infra/db/prod-init.sh"
for file in install.sh env.example IMAGE_DIGEST SHA256SUMS SHA256SUMS.sigstore.json; do
    mv "$stage/$file" "$directory/$file"
done
cd "$directory"
printf '%s\n' 'Der Installer richtet Verwalino ein, prüft die Installation und startet Verwalino.' \
    'Wenn die Ausgabe unten „bash scripts/self-host.sh start“ empfiehlt, führt der Installer diesen Befehl nach erfolgreichen Prüfungen für Sie aus. Schlägt eine Prüfung fehl, bricht der Installer mit einer Fehlermeldung ab.'
if [[ -e "$VERWALINO_CONFIG" ]]; then
    bash scripts/self-host.sh init </dev/null || fail 'Die Einrichtung mit „init“ ist fehlgeschlagen.'
else
    init_args=(--image "$image")
    [[ -z "$https" ]] || init_args+=(--https "$https")
    [[ -z "$proxy" ]] || init_args+=(--proxy "$proxy")
    [[ -z "$port" ]] || init_args+=(--port "$port")
    bash scripts/self-host.sh init "${init_args[@]}" </dev/null || fail 'Die Einrichtung mit „init“ ist fehlgeschlagen.'
fi
help_text=$(bash scripts/self-host.sh help </dev/null 2>&1 || true)
if [[ "$help_text" == *doctor* ]]; then
    bash scripts/self-host.sh doctor </dev/null || fail 'Die Prüfung mit „doctor“ ist fehlgeschlagen.'
fi
printf 'Verwalino wird jetzt gestartet. Das kann einige Minuten dauern.\n'
# Keep stdout/stderr attached: never capture or persist the setup token.
bash scripts/self-host.sh start </dev/null || fail 'Verwalino konnte nicht gestartet werden. Beheben Sie den Fehler und wiederholen Sie die Installation derselben Version mit --force.'
# Only after a successful start. PWD is the cleaned absolute installation directory.
printf 'Installation abgeschlossen. Mit diesen Befehlen können Sie die Installation später prüfen.\n  cd %q\n  bash scripts/self-host.sh status\n' "$PWD"
if [[ "$help_text" == *doctor* ]]; then
    printf '  bash scripts/self-host.sh doctor\n'
fi
}

main "$@"
