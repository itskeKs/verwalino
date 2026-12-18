#!/usr/bin/env bash
# Portable first installation. Never source the configuration as shell code.
set -euo pipefail
export LC_ALL=C
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${VERWALINO_CONFIG:-$ROOT/.env.selfhost}"
[[ "$CONFIG" = /* ]] || CONFIG="$PWD/$CONFIG"
TMP_DIR=""
LOCKED=0
RESTORE_DB=0
RESTORE_SCRATCH=0
RESTORE_WINDOW=0
RESTORE_ACTIVE=0
RESTORE_DOCUMENTS_STARTED=0
RESTORE_LIVE_EXISTED=0
RESTORE_SWAP_FINISHED=0
UPDATE_DIR=""
UPDATE_LOG=""
UPDATE_ACTIVE=0
UPDATE_PHASE=""
UPDATE_PREVIOUS_IMAGE=""
UPDATE_LOCAL_ID=""
BACKUP_ARCHIVE=""
BACKUP_SCHEMA=""
# move-data: the named documents volume that the backup reads, and how far the move has come.
LEGACY_DOCUMENTS_VOLUME=""
MOVE_DIRECTORY=""
MOVE_PGDATA=""
MOVE_DOCUMENTS=""
MOVE_PHASE=""
MOVE_COPYING=0
MOVE_DB_STARTED=0
# Storage and mail are configured only through the private file.
export VERWALINO_DATA_DIR=''
export HV_SMTP_HOST='' HV_SMTP_PORT='' HV_SMTP_FROM='' HV_SMTP_SECURITY=''
export HV_SMTP_USERNAME='' HV_SMTP_PASSWORD='' HV_SMTP_TIMEOUT_SECONDS=''

fail() { printf '%s\n' "$1" >&2; exit 1; }
cleanup() {
    local status="${1:-$?}"
    trap '' PIPE
    set +e
    trap '' HUP INT TERM
    if [[ "$status" != 0 && "$UPDATE_ACTIVE" = 1 ]]; then
        UPDATE_ACTIVE=0
        # Recovery must complete before releasing the installation lock.
        update_rollback >> "$UPDATE_LOG" 2>&1
    fi
    if [[ -n "$UPDATE_PHASE" ]]; then
        if [[ "$status" = 129 || "$status" = 130 || "$status" = 143 ]]; then
            if stop_writers; then
                printf 'Update vor der Umstellung unterbrochen. Konfiguration und Daten sind unverändert. Die App ist angehalten. Führen Sie „start“ aus.\n' >&2
            else
                printf 'Update vor der Umstellung unterbrochen. Konfiguration und Daten sind unverändert. Es ließ sich nicht bestätigen, dass die App angehalten ist. Prüfen Sie mit „status“ den Zustand, bevor Sie „start“ ausführen.\n' >&2
            fi
        elif [[ "$status" != 0 && "$UPDATE_PHASE" = stopped ]]; then
            printf 'Update vor der Umstellung fehlgeschlagen. Konfiguration und Daten sind unverändert. Die App ist angehalten. Führen Sie „start“ aus.\n' >&2
        fi
    fi
    move_cleanup "$status"
    restore_cleanup "$status"
    [[ -z "$UPDATE_DIR" ]] || rm -rf "$UPDATE_DIR" || \
        printf 'Das private Update-Verzeichnis %s konnte nicht entfernt werden. Es enthält eine vollständige Kopie der Konfiguration. Entfernen Sie es, nachdem Sie die Wiederherstellung geprüft haben.\n' "$UPDATE_DIR" >&2 || true
    if [[ "$LOCKED" = 1 ]]; then
        rmdir "$CONFIG.lock" || printf 'Die Installationssperre %s konnte nicht aufgehoben werden. Stellen Sie vor dem Entfernen sicher, dass kein Installer läuft.\n' "$CONFIG.lock" >&2 || true
    fi
    if [[ -n "$UPDATE_LOG" ]]; then cat "$UPDATE_LOG" >&3 2>/dev/null || true; fi
    return "$status"
}

restore_cleanup() {
    local status="$1"
    if [[ "$status" != 0 && "$RESTORE_ACTIVE" = 1 ]]; then
        if [[ "$RESTORE_WINDOW" = 0 ]]; then
            if [[ "$RESTORE_SCRATCH" = 1 ]]; then
                compose exec -T db dropdb -U app_migrator --if-exists hausverwaltung_restore || \
                    printf 'Die temporäre Datenbank hausverwaltung_restore konnte nicht entfernt werden. Entfernen Sie sie, bevor Sie „restore“ erneut ausführen.\n' >&2 || true
            fi
            printf 'Wiederherstellung vor der Umstellung fehlgeschlagen. Die bisherige Datenbank und die Dokumente sind unverändert. Beheben Sie den gemeldeten Fehler und führen Sie „restore“ erneut aus.\n' >&2 || true
            archive_tool discard-documents || printf 'Die zwischengespeicherten Dokumente konnten nicht entfernt werden. Prüfen Sie die Verzeichnisse .restore-* im Dokumenten-Volume.\n' >&2 || true
        else
            recover_restore
        fi
    fi
    if [[ "$RESTORE_DB" = 1 ]]; then
        compose stop db || printf 'Der Dienst db konnte nicht angehalten werden. Führen Sie aus: bash scripts/self-host.sh stop\n' >&2 || true
    fi
    [[ -z "$TMP_DIR" ]] || rm -rf "$TMP_DIR" || printf 'Das private Zwischenverzeichnis %s konnte nicht entfernt werden.\n' "$TMP_DIR" >&2 || true
    return "$status"
}
trap cleanup EXIT
trap 'trap "" HUP INT TERM; exit 129' HUP
trap 'trap "" HUP INT TERM; exit 130' INT
trap 'trap "" HUP INT TERM; exit 143' TERM

config_filename_valid() { [[ "${CONFIG##*/}" =~ ^\.env\.[a-zA-Z0-9._-]+$ ]]; }

usage() {
    cat <<'HELP'
Aufruf: bash scripts/self-host.sh COMMAND
  init [--https DOMAIN] [--port PORT] [--image REGISTRY/IMAGE@sha256:DIGEST]
       [--proxy DOMAIN] [--proxy-subnet PRIVATE_IPV4_CIDR]
  start                         Image bauen oder laden, Datenbank migrieren, Verwalino starten
                                Bei leerer Installation den Einrichtungs-Token für den Browser anzeigen
  admin --org NAME --email EMAIL [--name NAME] [--password-stdin]
  diagnose [--out DIR]           Diagnosepaket ohne sensible Angaben in diagnostics/ neben der Konfiguration speichern
  status                        Container dieser Installation anzeigen
  doctor                        Installation prüfen und Hinweise ausgeben. Bei blockierenden Fehlern gilt Exit-Code 1.
  stop                          Container anhalten, ohne Daten zu löschen
  backup [--out DIR]            Datenbank und Dokumente im laufenden Betrieb sichern
  restore FILE [--yes]          Daten einer angehaltenen Installation ersetzen
  update [--image REGISTRY/IMAGE@sha256:DIGEST] [--yes]
                                Daten sichern, migrieren und prüfen. Bei einem Fehler Daten wiederherstellen.
  move-data                     Daten aus den benannten Volumes ins Datenverzeichnis verschieben
Standardmäßig läuft Verwalino lokal per HTTP auf 127.0.0.1:18080. SMTP ist aus.
„init --https DOMAIN“ verwendet den mitgelieferten Caddy für TLS.
„init --proxy DOMAIN“ erwartet einen eigenen Reverse-Proxy, der TLS übernimmt. Wählen Sie eine der beiden Optionen.
KI bleibt aus, bis ein Administrator sie in den Einstellungen konfiguriert.
Für den optionalen Mailversand tragen Sie HV_SMTP_HOST und HV_SMTP_FROM in die private Konfiguration ein.
Weitere Einstellungen: HV_SMTP_PORT (Standard 587, Bereich 1–65535),
HV_SMTP_SECURITY (starttls oder tls, Standard starttls),
HV_SMTP_USERNAME und HV_SMTP_PASSWORD (nur gemeinsam), HV_SMTP_TIMEOUT_SECONDS (Standard 15, Bereich 1–60).
Für Änderungen an den Mail-Einstellungen ist kein erneutes „init“ erforderlich. Siehe DEPLOY.md.
SMTP-Werte dürfen wegen der Compose-Interpolation kein $ enthalten.
Leerraum am Anfang und Ende von Host und Absender wird entfernt. Werte, die nur aus Leerraum bestehen, sind ungültig.
Ungültige Mail-Einstellungen blockieren auch „stop“ und „status“, bis Sie die Werte korrigiert haben.
Ist SMTP konfiguriert, bietet Verwalino „Passwort vergessen“ und Einladungen per E-Mail an. Die Links in den Mails zeigen auf die Adresse dieser Installation (HTTPS-Domain oder http://127.0.0.1:PORT).
Anfragen erhalten immer eine ID. Die optionale Fehlerverfolgung ist standardmäßig aus.
HV_SUPPORT_URL legt den Link für manuelle Meldungen fest. Exportieren Sie die Variable außerhalb der privaten Konfiguration.
HV_DIAGNOSTICS_DIR legt das Verzeichnis für den Fehlerpuffer pro Host fest. Setzen Sie die Variable im API-Prozess. Siehe DEPLOY.md.
HV_SESSION_MAX_AGE_SECONDS legt fest, wie viele Sekunden ein Sitzungs-Cookie gültig bleibt (Standard 7200, höchstens 2592000 = 30 Tage). Setzen Sie die Variable im API-Prozess außerhalb der privaten Konfiguration. Compose reicht sie nicht weiter. Bei einem höheren Wert verweigert die Anwendung den Start.
Abmeldungen werden unabhängig vom eingestellten Wert 30 Tage lang gespeichert. Ein höherer Wert macht daher kein Cookie einer abgemeldeten Sitzung wieder gültig. Erhöhen Sie den Wert frühestens 30 Tage nach einem Upgrade von v0.5.1 oder älter. Ein Wechsel von SESSION_SECRET ist kein Ersatz, da er auch zweite Faktoren und gespeicherte KI-Schlüssel ungültig macht. Siehe DEPLOY.md.
HV_ERROR_TRACKING_DSN und HV_ERROR_TRACKING_ENVIRONMENT aktivieren die Fehlerverfolgung für die App und die Worker. Exportieren Sie beide Variablen außerhalb der privaten Konfiguration. Siehe DEPLOY.md.
Exportieren Sie HV_RELEASE_ID, um die Version in der Fehlerverfolgung zu kennzeichnen. Standard ist die App-Version 0.1.0.
Der declaration-worker verarbeitet auch Rechnungen, mit den eigenen Modellen der Organisation und erst nach deren Zustimmung.
Exportieren Sie HV_INVOICE_EXTRACTION_ENABLED=false außerhalb der privaten Konfiguration, um dies für die App und den Worker auszuschalten. Siehe DEPLOY.md.
Der optionale inbox-worker (Profil inbox, ClamAV-Signaturen) prüft Dateien. Er hat keine Passwörter oder Schlüssel und keinen Netzwerkzugang zu einem KI-Anbieter.
Der declaration-worker liest unstrukturierte Dokumente im Posteingang mit den Modellen der Organisation und erst nach deren Zustimmung. Siehe DEPLOY.md.
Die Befehle „start“, „stop“ und „update“ halten auch einen vorhandenen inbox-worker an. Starten Sie ihn erneut, sobald die App bereit ist.
VERWALINO_CONFIG legt den Pfad zur privaten Konfigurationsdatei fest (Standard: .env.selfhost).
VERWALINO_DATA_DIR in der privaten Konfiguration legt das Datenverzeichnis auf dem Host fest
(Standard: infra/data neben docker-compose.yml). Verwenden Sie einen absoluten Pfad
ohne Leerraum, : oder $. PostgreSQL und Dokumente liegen in den Unterverzeichnissen
postgres/ und documents/. Führen Sie für bestehende Installationen mit benannten Volumes „move-data“ aus. Siehe DEPLOY.md.
Bei einem Image mit Digest benötigt „update“ die Option --image. Ein lokales Image wird neu gebaut.
Dieses Skript bietet keine unbeaufsichtigten Updates, keine Rückstufung von Migrationen und kein Löschen von Volumes an.
„update“ bewahrt das Backup auf. Bei einer Wiederherstellung gehen Schreibzugriffe nach dem Backup verloren.
Die Ausfallzeit beim Update umfasst auch das Backup. Schreibende App-Dienste werden zuerst angehalten. Pausieren Sie externe Schreibzugriffe.
Nach erfolgreichen lokalen Updates werden temporäre Update-Tags und ältere Tags für die Wiederherstellung entfernt.
„update“ protokolliert die Umstellung und die Wiederherstellung in <config-directory>/logs/update-*.log.
tmux oder screen sind optional. Eine geschlossene Ausgabe-Pipe unterbricht die Wiederherstellung nicht.
„init“ und „start“ lehnen einen belegten App-Port ab. Wählen Sie mit --port einen freien Port oder beenden Sie den Dienst, der ihn belegt.
Backups enthalten weder die private Konfiguration noch Passwörter, Schlüssel oder Zertifikate. Sichern Sie die Konfiguration separat.
Backups landen standardmäßig im privaten Verzeichnis backups/ der Installation. Das Wurzelverzeichnis der Installation ist als Ziel unzulässig.
„restore“ bereitet Datenbank und Dokumente in einem Zwischenbereich vor, bevor es die Daten der angehaltenen Installation ersetzt.
Wenn .restore-*-Verzeichnisse übrig geblieben sind, prüfen Sie die aktiven Daten und entfernen Sie das Zwischenverzeichnis, bevor Sie „restore“ wiederholen.
Öffnen Sie beim ersten Start die angezeigte /setup-Adresse und geben Sie den Einrichtungs-Token ein. Er gilt 24 Stunden.
Ein weiterer Aufruf von „start“ ersetzt einen unbenutzten Token. Der Token wird nie in dieser Datei gespeichert.
Der Befehl „admin“ ist die Alternative zur Einrichtung im Browser.
Für die öffentliche Registrierung benötigen Sie eine separate gehostete Installation mit HV_PUBLIC_HOST und SMTP.
Der portable Installer aktiviert die öffentliche Registrierung nicht.
Sie können die App für den verwalteten Server über config/.env.hosted-app aktivieren (nur deploy-server.sh). Siehe DEPLOY.md.
Tragen Sie HV_DEPLOYMENT_MODE, HV_PUBLIC_HOST und HV_ALLOWED_HOSTS niemals in die private Konfiguration des Installers ein.
Für Anmeldesperren gelten beim Selbsthosting weniger strenge Regeln. Caddys privates Proxy-Subnetz liefert FORWARDED_ALLOW_IPS,
damit Anmeldeversuche pro Client-IP begrenzt werden können. Den Befehl „admin_cli unlock“ finden Sie in DEPLOY.md.
HELP
}

validate_port() {
    [[ "$1" =~ ^[1-9][0-9]{3,4}$ ]] && (( 10#$1 >= 1024 && 10#$1 <= 65535 ))
}
check_port() {
    if (exec 3<>"/dev/tcp/127.0.0.1/$VERWALINO_PORT") 2>/dev/null; then
        fail "Port $VERWALINO_PORT ist bereits belegt. Wählen Sie mit --port einen freien Port oder beenden Sie den Dienst, der ihn belegt."
    fi
}
validate_domain() {
    local domain="$1" label
    [[ ${#domain} -le 253 && "$domain" =~ ^[a-z0-9.-]+$ && "$domain" = *.* && "$domain" != *..* ]] || return 1
    [[ "${domain##*.}" =~ [a-z] ]] || return 1
    local labels
    IFS=. read -r -a labels <<< "$domain"
    for label in "${labels[@]}"; do
        [[ ${#label} -le 63 && "$label" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || return 1
    done
    [[ "$domain" != *. ]]
}
validate_image() {
    [[ "$1" = verwalino:local || "$1" =~ ^[a-zA-Z0-9][a-zA-Z0-9./:_-]*@sha256:[a-f0-9]{64}$ ]]
}
validate_subnet() {
    local subnet="$1" address prefix octet number=0
    [[ "$subnet" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/(2[4-8])$ ]] || return 1
    address="${subnet%/*}"; prefix="${subnet#*/}"
    local octets
    IFS=. read -r -a octets <<< "$address"
    for octet in "${octets[@]}"; do
        [[ "$octet" =~ ^(0|[1-9][0-9]{0,2})$ ]] && (( 10#$octet <= 255 )) || return 1
        number=$(( (number << 8) + 10#$octet ))
    done
    # Only aligned private subnets may become trusted proxy networks.
    (( (number & ((1 << (32-prefix)) - 1)) == 0 )) || return 1
    (( (number >> 24) == 10 || (number >> 20) == 2753 || (number >> 16) == 49320 ))
}
# Value of a dotted IPv4 address as an integer; fails on anything else.
ipv4_number() {
    local octet number=0 octets
    [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
    IFS=. read -r -a octets <<< "$1"
    for octet in "${octets[@]}"; do
        (( 10#$octet <= 255 )) || return 1
        number=$(( (number << 8) + 10#$octet ))
    done
    printf '%s\n' "$number"
}
# Two address ranges (CIDR) overlap exactly when they agree on the leading bits of the shorter prefix.
# Anything that is not an IPv4 range never overlaps: only Docker's IPv4 pools can collide with the proxy subnet.
subnets_overlap() {
    local first_address second_address first_prefix="${1#*/}" second_prefix="${2#*/}" prefix mask
    first_address=$(ipv4_number "${1%/*}") && second_address=$(ipv4_number "${2%/*}") || return 1
    [[ "$first_prefix" =~ ^[0-9]{1,2}$ && "$second_prefix" =~ ^[0-9]{1,2}$ ]] || return 1
    (( 10#$first_prefix <= 32 && 10#$second_prefix <= 32 )) || return 1
    prefix=$(( 10#$first_prefix < 10#$second_prefix ? 10#$first_prefix : 10#$second_prefix ))
    mask=$(( (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF ))
    (( (first_address & mask) == (second_address & mask) ))
}
validate_settings() {
    local smtp_port="${HV_SMTP_PORT:-587}" smtp_timeout="${HV_SMTP_TIMEOUT_SECONDS:-15}"
    local key
    validate_port "$VERWALINO_PORT" || fail 'Der Port muss zwischen 1024 und 65535 liegen.'
    validate_image "$VERWALINO_IMAGE" || fail 'Verwenden Sie das lokal gebaute Image oder geben Sie ein Image mit SHA-256-Digest an.'
    validate_subnet "$VERWALINO_PROXY_SUBNET" || fail 'Geben Sie für das Proxy-Subnetz die Netzadresse eines privaten IPv4-Netzes mit einem Präfix von /24 bis /28 an.'
    [[ -z "$VERWALINO_DATA_DIR" || "$VERWALINO_DATA_DIR" = /* && "$VERWALINO_DATA_DIR" != *[[:space:]:\$]* ]] ||
        fail 'VERWALINO_DATA_DIR muss ein absoluter Pfad ohne Leerraum, : oder $ sein.'
    case "$VERWALINO_MODE" in
        local) [[ -z "$VERWALINO_DOMAIN" ]] || fail 'Im lokalen Modus darf keine Domain angegeben sein.' ;;
        https|proxy) validate_domain "$VERWALINO_DOMAIN" || fail 'Die Modi https und proxy benötigen einen DNS-Hostnamen in Kleinbuchstaben, ohne Schema oder Port.' ;;
        *) fail 'Unbekannter Installationsmodus.' ;;
    esac
    for key in HV_SMTP_HOST HV_SMTP_PORT HV_SMTP_FROM HV_SMTP_SECURITY HV_SMTP_USERNAME HV_SMTP_PASSWORD HV_SMTP_TIMEOUT_SECONDS; do
        [[ "${!key}" != *'$'* ]] || fail "$key darf kein \$ enthalten (Compose-Interpolation)."
    done
    [[ "$HV_SMTP_HOST" =~ [^[:space:]] && "$HV_SMTP_FROM" =~ [^[:space:]] || -z "$HV_SMTP_HOST" && -z "$HV_SMTP_FROM" ]] ||
        fail 'HV_SMTP_HOST und HV_SMTP_FROM müssen gemeinsam gesetzt oder beide leer sein.'
    case "${HV_SMTP_SECURITY:-starttls}" in
        starttls|tls) ;;
        *) fail 'HV_SMTP_SECURITY muss starttls oder tls sein; plain ist nicht erlaubt.' ;;
    esac
    [[ -n "$HV_SMTP_USERNAME" && -n "$HV_SMTP_PASSWORD" || -z "$HV_SMTP_USERNAME" && -z "$HV_SMTP_PASSWORD" ]] ||
        fail 'HV_SMTP_USERNAME und HV_SMTP_PASSWORD müssen gemeinsam gesetzt oder beide leer sein.'
    if [[ ! "$smtp_port" =~ ^[0-9]{1,5}$ ]] || (( 10#$smtp_port < 1 || 10#$smtp_port > 65535 )); then
        fail 'HV_SMTP_PORT muss eine ganze Zahl zwischen 1 und 65535 sein.'
    fi
    if [[ ! "$smtp_timeout" =~ ^[0-9]{1,2}$ ]] || (( 10#$smtp_timeout < 1 || 10#$smtp_timeout > 60 )); then
        fail 'HV_SMTP_TIMEOUT_SECONDS muss eine ganze Zahl zwischen 1 und 60 sein.'
    fi
}
lock_config() {
    mkdir "$CONFIG.lock" 2>/dev/null || { printf 'Ein anderer Vorgang läuft bereits. Wenn kein Vorgang läuft, prüfen Sie, ob das .lock-Verzeichnis von einem früheren Vorgang übrig geblieben ist.\n' >&2; return 1; }
    LOCKED=1
}
load_config() {
    [[ ! -L "$CONFIG" && -f "$CONFIG" ]] || fail 'Führen Sie zuerst „init“ aus. Die Konfigurationsdatei darf kein symbolischer Link sein.'
    private_config_mode || fail 'Die Konfigurationsdatei muss die Dateirechte 0600 oder 0400 haben.'
    read_config
    validate_settings
    config_environment
}
private_config_mode() {
    local permissions
    permissions=$(stat -c '%a' "$CONFIG" 2>/dev/null || stat -f '%Lp' "$CONFIG")
    [[ "$permissions" = 600 || "$permissions" = 400 ]]
}
read_config() {
    local line key value seen='|'
    VERWALINO_DATA_DIR=''
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in ''|\#*) continue ;; esac
        [[ "$line" = *=* ]] || fail 'Ungültige Zeile in der Konfigurationsdatei.'
        key="${line%%=*}"; value="${line#*=}"
        case "$key" in
            VERWALINO_MODE|VERWALINO_DOMAIN|VERWALINO_PORT|VERWALINO_IMAGE|VERWALINO_PROXY_SUBNET|VERWALINO_DATA_DIR|MIGRATOR_PASSWORD|APP_RW_PASSWORD|APP_WORKER_PASSWORD|APP_REVIEW_PASSWORD|SESSION_SECRET) ;;
            HV_SMTP_HOST|HV_SMTP_PORT|HV_SMTP_FROM|HV_SMTP_SECURITY|HV_SMTP_USERNAME|HV_SMTP_PASSWORD|HV_SMTP_TIMEOUT_SECONDS) ;;
            *) fail 'Unbekannter Konfigurationsschlüssel.' ;;
        esac
        [[ "$seen" != *"|$key|"* ]] || fail 'Doppelter Konfigurationsschlüssel.'
        seen="$seen$key|"
        export "$key=$value"
    done < "$CONFIG"
    for key in VERWALINO_MODE VERWALINO_DOMAIN VERWALINO_PORT VERWALINO_IMAGE VERWALINO_PROXY_SUBNET MIGRATOR_PASSWORD APP_RW_PASSWORD APP_WORKER_PASSWORD APP_REVIEW_PASSWORD SESSION_SECRET; do
        [[ "$seen" = *"|$key|"* ]] || fail 'Die Konfigurationsdatei ist unvollständig. Stellen Sie die ursprüngliche Datei wieder her, ohne neue Passwörter und Schlüssel zu erzeugen.'
    done
    for key in MIGRATOR_PASSWORD APP_RW_PASSWORD APP_WORKER_PASSWORD APP_REVIEW_PASSWORD SESSION_SECRET; do
        [[ "${!key}" =~ ^[a-f0-9]{64}$ ]] || fail 'Passwörter und Schlüssel müssen aus 64 Hexadezimalzeichen in Kleinbuchstaben bestehen.'
    done
}
config_environment() {
    local key value
    for key in HV_SMTP_HOST HV_SMTP_FROM; do
        value="${!key}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        export "$key=$value"
    done
    # VERWALINO_PUBLIC_HOST is the host of mailbox links (HV_PUBLIC_HOST of the app): the domain in https mode, empty in
    # local mode, where the app links to its own loopback port. Derived like the allowed hosts, never an operator key.
    CONFIG_ENVIRONMENT=(VERWALINO_ALLOWED_HOSTS=localhost,127.0.0.1 VERWALINO_PUBLIC_HOST=
        VERWALINO_COOKIE_SECURE=false VERWALINO_COOKIE_NAME=hv_session)
    if [[ "$VERWALINO_MODE" = https || "$VERWALINO_MODE" = proxy ]]; then
        CONFIG_ENVIRONMENT=("VERWALINO_ALLOWED_HOSTS=$VERWALINO_DOMAIN,localhost,127.0.0.1" "VERWALINO_PUBLIC_HOST=$VERWALINO_DOMAIN"
            VERWALINO_COOKIE_SECURE=true VERWALINO_COOKIE_NAME=__Host-hv_session)
    fi
    export "${CONFIG_ENVIRONMENT[@]}"
    # Explicit files/projects and profiles must not inherit caller overrides.
    unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES
}
compose() {
    local profiles=(--profile ops)
    if [[ "$VERWALINO_MODE" = https ]]; then profiles+=(--profile https); fi
    docker compose --project-name verwalino --env-file "$CONFIG" \
        -f "$ROOT/infra/docker-compose.yml" "${profiles[@]}" "$@"
}

application_url() {
    if [[ "$VERWALINO_MODE" = https || "$VERWALINO_MODE" = proxy ]]; then
        printf 'https://%s\n' "$VERWALINO_DOMAIN"
    else
        printf 'http://127.0.0.1:%s\n' "$VERWALINO_PORT"
    fi
}

data_directory() { printf '%s\n' "${VERWALINO_DATA_DIR:-$ROOT/infra/data}"; }

# A subdirectory of the data directory that is missing or holds nothing at all (hidden entries count).
data_subdirectory_empty() (
    local subdirectory="$1/$2"
    # PostgreSQL may have restricted access to container users. An unreadable
    # directory is not evidence that the database is absent.
    if [[ -d "$1" && ! -x "$1" ]]; then return 1; fi
    [[ -e "$subdirectory" ]] || return 0
    [[ -d "$subdirectory" && -r "$subdirectory" && -x "$subdirectory" ]] || return 1
    set +f
    unset GLOBIGNORE
    shopt -u failglob
    shopt -s dotglob nullglob
    local entries=("$subdirectory"/*)
    [[ "${#entries[@]}" = 0 ]]
)

postgres_directory_empty() { data_subdirectory_empty "$1" postgres; }

# The Docker volumes of the named-volume releases: one lookup for the refusal and for move-data.
legacy_volume_names() {
    docker volume ls --quiet --filter label=com.docker.compose.project=verwalino \
        --filter "label=com.docker.compose.volume=$1"
}

refuse_legacy_volumes() {
    local directory kind volumes legacy=''
    directory=$(data_directory)
    postgres_directory_empty "$directory" || return 0
    for kind in pgdata documents; do
        volumes=$(legacy_volume_names "$kind") ||
            fail 'Docker-Volumes konnten nicht geprüft werden. Es wurde nichts geändert.'
        if [[ -n "$volumes" ]]; then legacy="${legacy:+$legacy, }${volumes//$'\n'/, }"; fi
    done
    [[ -z "$legacy" ]] || fail "Abbruch: Die Docker-Volumes $legacy sind noch vorhanden, aber $directory/postgres fehlt oder ist leer.
Es wurde nichts geändert. Ein Start würde mit einer leeren Datenbank beginnen. Die Daten verschiebt: bash scripts/self-host.sh move-data
Siehe DEPLOY.md, Abschnitt Existing installations with named volumes."
}

# The data mounts never create their host path, so a missing directory cannot start
# an empty database. The installer creates only the two subdirectories. An existing
# empty directory (the mount point of a disk that is not mounted) is not detected.
require_data_directory() {
    if [[ -n "$VERWALINO_DATA_DIR" && ! -d "$VERWALINO_DATA_DIR" ]]; then
        fail "Abbruch: Das Datenverzeichnis $VERWALINO_DATA_DIR existiert nicht oder ist kein Verzeichnis.
Es wurde nichts geändert. Das Verzeichnis muss vor dem Befehl vorhanden sein (zum Beispiel muss die Festplatte eingebunden sein)."
    fi
}

prepare_data_directory() {
    local directory
    require_data_directory
    directory=$(data_directory)
    mkdir -p "$directory/postgres" "$directory/documents" ||
        fail "Abbruch: Die Unterverzeichnisse postgres und documents in $directory konnten nicht angelegt werden. Es wurde kein Container gestartet."
}

container_state() { compose ps --all --format '{{.State}}|{{.Health}}|{{.ID}}' "$1"; }

stop_inbox_worker() {
    local container_id
    container_id=$(compose ps --all --quiet inbox-worker) || return $?
    if [[ -n "$container_id" ]]; then compose stop inbox-worker; fi
}

stop_writers() { stop_inbox_worker && compose stop app declaration-worker migrate bootstrap; }

start_declaration_worker_for_schema() {
    # The portable worker first shipped with organization AI settings in 0178.
    # Restoring an older image must retain that release's app-only topology.
    [[ "$1" =~ ^[0-9]{4}$ ]] || return 1
    if [[ "$1" > 0177 ]]; then
        compose up -d --no-deps --wait --wait-timeout 120 declaration-worker
    fi
}

config_fingerprint() {
    local key
    for key in VERWALINO_MODE VERWALINO_DOMAIN VERWALINO_PORT VERWALINO_IMAGE VERWALINO_PROXY_SUBNET; do
        printf '%s=%s\n' "$key" "${!key}"
    done | openssl dgst -sha256 | awk '{print $NF}'
}

archive_tool() {
    local status=0 probe=0
    # Run the archive module of the selected image: a release ships no backend/,
    # and the module then always matches the image. Override the server
    # entrypoint. Root is needed for the private host bind and app-owned files.
    # Only CHOWN/DAC_OVERRIDE are added to the dropped caps.
    compose run --rm --no-deps -T --user 0:0 --cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint python \
        --env "BACKUP_OWNER=$(id -u):$(id -g)" --volume "$TMP_DIR:/backup" app -m app.selfhost_backup \
        "$@" /backup /data/documents < /dev/null || status=$?
    if [[ "$status" != 0 ]]; then
        # Python exits 1 for a missing module, as the module does for its own
        # refusals, so ask the image instead of reading Python's message.
        image_archive_module || probe=$?
        [[ "$probe" != 3 ]] || printf 'Dieses Image unterstützt noch keine Backups. Aktualisieren Sie zuerst das Image.\n' >&2
    fi
    return "$status"
}

# Exit status 0: the image has the archive module; 3: it has none; else unknown.
image_archive_module() {
    docker run --rm --pull never --network none --read-only --user 10001:10001 \
        --cap-drop ALL --security-opt no-new-privileges --entrypoint python "$VERWALINO_IMAGE" \
        -c 'import importlib.util, sys; sys.exit(0 if importlib.util.find_spec("app.selfhost_backup") else 3)' \
        < /dev/null 2>/dev/null
}

image_target() {
    docker run --rm --pull never --network none --read-only --user 10001:10001 \
        --cap-drop ALL --security-opt no-new-privileges --entrypoint python "$VERWALINO_IMAGE" \
        -c 'from app.deployment import TARGET; print(TARGET)' < /dev/null 2>/dev/null
}

doctor_report() {
    case "$1" in
        OK) doctor_ok=$((doctor_ok + 1)) ;;
        WARN) doctor_warn=$((doctor_warn + 1)) ;;
        FEHLER) doctor_errors=$((doctor_errors + 1)) ;;
    esac
    printf '%s %s: %s\n' "$1" "$2" "$3"
}

doctor_version_at_least() {
    local version="${1#v}" major minor
    [[ "$version" =~ ^([0-9]+)\.([0-9]+)(\.|$) ]] || return 1
    major="${BASH_REMATCH[1]}"; minor="${BASH_REMATCH[2]}"
    (( 10#$major > $2 || (10#$major == $2 && 10#$minor >= $3) ))
}

doctor_disk() {
    local label="$1" path="$2" available
    # df -P uses one row per filesystem; -k makes the thresholds portable.
    if [[ -z "$path" ]] || ! available=$(df -Pk "$path" 2>/dev/null | awk 'END {print $4}') ||
        [[ ! "$available" =~ ^[0-9]+$ ]]; then
        doctor_report WARN "$label" 'Speicher nicht messbar; freien Platz am Docker-Host bzw. in Docker Desktop und im Checkout mit df -Pk prüfen.'
    elif (( available < 2097152 )); then
        doctor_report FEHLER "$label" 'Weniger als 2 GiB frei; Speicher freigeben oder Datenträger vergrößern, dann doctor erneut ausführen.'
    elif (( available < 10485760 )); then
        doctor_report WARN "$label" 'Weniger als 10 GiB frei; vor Backups und Updates Speicher freigeben oder Datenträger vergrößern.'
    else
        doctor_report OK "$label" 'Mindestens 10 GiB frei; vor Backups zusätzlichen Platz für Datenkopien vorhalten.'
    fi
}

# Reads a service's container once; the findings and the checks that depend on it all decide from these values.
# doctor_<service>_read is 1 when Compose answered, and an empty state then means that no container exists.
doctor_container_read() {
    local service="$1" row state health id
    [[ "$doctor_compose_ready" = 1 ]] && row=$(container_state "$service" 2>/dev/null) || return 0
    IFS='|' read -r state health id <<< "$row"
    printf -v "doctor_${service}_read" '%s' 1
    printf -v "doctor_${service}_state" '%s' "$state"
    printf -v "doctor_${service}_health" '%s' "$health"
    printf -v "doctor_${service}_id" '%s' "$id"
}

doctor_container() {
    local service="$1" read_key="doctor_${1}_read" state_key="doctor_${1}_state" health_key="doctor_${1}_health" hint
    local state="${!state_key}" health="${!health_key}"
    hint="Mit bash scripts/self-host.sh start starten; Protokolle: $doctor_logs $service"
    if [[ "${!read_key}" != 1 ]]; then
        doctor_report WARN "Container $service" "Status nicht prüfbar; Docker und Konfiguration prüfen. $hint"
        return
    fi
    case "$state:$health" in
        running:healthy|running:)
            if [[ "$health" = healthy || "$service" = caddy ]]; then
                doctor_report OK "Container $service" "Läuft${health:+ und ist gesund}; bei Problemen Protokolle ansehen: $doctor_logs $service"
            else
                doctor_report WARN "Container $service" "Healthcheck fehlt. $hint"
            fi ;;
        restarting:*|*:unhealthy|dead:*|paused:*) doctor_report FEHLER "Container $service" "Zustand $state${health:+/$health}. $hint" ;;
        *) doctor_report WARN "Container $service" "Zustand ${state:-nicht angelegt}${health:+/$health}. $hint" ;;
    esac
}

doctor_owned_port() {
    local service="$1" port="$2" internal="$3" state_key="doctor_${1}_state" id_key="doctor_${1}_id" owner mapping
    [[ "$doctor_compose_ready" = 1 && "${!state_key}" = running && -n "${!id_key}" ]] || return 1
    owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "${!id_key}" 2>/dev/null) || return 1
    [[ "$owner" = "$ROOT/infra/docker-compose.yml" ]] || return 1
    mapping=$(compose port "$service" "$internal" 2>/dev/null) || return 1
    [[ "$mapping" = *":$port" ]]
}

# Return 0 for an occupied port, 1 for free, 2 for unavailable inspection.
doctor_port_busy() {
    local port="$1" output status
    if command -v ss >/dev/null && output=$(ss -H -ltn "sport = :$port" 2>/dev/null); then
        [[ -n "$output" ]] && return 0
        return 1
    fi
    if command -v lsof >/dev/null; then
        status=0
        output=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null) || status=$?
        [[ -n "$output" && "$status" = 0 ]] && return 0
        [[ "$status" = 1 ]] && return 1
    fi
    if command -v nc >/dev/null; then
        if nc -z -w 2 127.0.0.1 "$port" >/dev/null 2>&1 || nc -z -w 2 ::1 "$port" >/dev/null 2>&1; then return 0; fi
        return 1
    fi
    return 2
}

doctor_port() {
    local port="$1" service="$2" internal="$3" status=0
    doctor_port_busy "$port" || status=$?
    if [[ "$status" = 2 ]]; then
        doctor_report WARN "Port $port" 'Belegung nicht prüfbar; ss (iproute2), lsof oder nc installieren und doctor erneut ausführen.'
    elif doctor_owned_port "$service" "$port" "$internal"; then
        doctor_report OK "Port $port" "Vom eigenen Container $service veröffentlicht; bei Problemen $doctor_logs $service ausführen."
    elif [[ "$status" = 0 ]]; then
        doctor_report FEHLER "Port $port" "Durch einen fremden Dienst belegt; mit ss -ltnp oder lsof -iTCP:$port den Dienst ermitteln und dessen Portfreigabe korrigieren."
    else
        doctor_report OK "Port $port" 'Frei; die Installation kann diesen Port beim nächsten start belegen.'
    fi
}

doctor_proxy_subnet() {
    local ids rows subnets project network name subnet found=0
    # One listing and one inspect of all networks, read as "ranges|project|network|name": the name is last because
    # it is free text. Without a readable list nothing is claimed.
    if [[ "$config_valid" != 1 || "$daemon_ready" != 1 ]] || ! ids=$(docker network ls -q 2>/dev/null) || [[ -z "$ids" ]] ||
        ! rows=$(docker network inspect --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}|{{index .Labels "com.docker.compose.project"}}|{{index .Labels "com.docker.compose.network"}}|{{.Name}}' $ids 2>/dev/null) ||
        [[ -z "$rows" ]]; then
        doctor_report WARN Proxy-Subnetz 'Docker-Netzwerke oder Proxy-Subnetz nicht lesbar; Docker-Daemon und VERWALINO_PROXY_SUBNET prüfen, Überschneidungen mit docker network ls und docker network inspect vergleichen, dann doctor erneut ausführen.'
        return
    fi
    while IFS='|' read -r subnets project network name; do
        # start creates the Compose network "proxy" of project "verwalino" with exactly this subnet, so it never
        # conflicts with itself. Both Compose labels identify it: any user can create a network named
        # verwalino_proxy with another range, and that one is a real conflict. The installation's other networks
        # (backend, egress) get their ranges from Docker's pools and are compared: a changed key can name a range
        # one of them already holds, and Docker then refuses the proxy network.
        if [[ "$project" = verwalino && "$network" = proxy ]]; then continue; fi
        for subnet in $subnets; do
            if subnets_overlap "$VERWALINO_PROXY_SUBNET" "$subnet"; then
                found=1
                doctor_report FEHLER Proxy-Subnetz "$VERWALINO_PROXY_SUBNET überschneidet sich mit dem Docker-Netzwerk $name ($subnet); VERWALINO_PROXY_SUBNET in der privaten Konfiguration auf einen freien privaten Bereich (/24 bis /28) setzen. Vorgehen in DEPLOY.md, Abschnitt \"Changing the proxy subnet\", danach doctor erneut ausführen."
                break
            fi
        done
    done <<< "$rows"
    if [[ "$found" = 0 ]]; then
        doctor_report OK Proxy-Subnetz "$VERWALINO_PROXY_SUBNET überschneidet sich mit keinem anderen Docker-Netzwerk; nach einer Änderung des Bereichs doctor vor start erneut ausführen."
    fi
}

doctor_sql() {
    compose exec -T db psql -X --set ON_ERROR_STOP=1 -U app_migrator -d hausverwaltung -Atc "$1" 2>/dev/null
}

doctor_database() {
    local table schema target count
    if [[ "$doctor_db_state" != running ]]; then
        doctor_report WARN Migration 'Datenbank läuft nicht; bash scripts/self-host.sh start ausführen und doctor wiederholen.'
        doctor_report WARN Organisation 'Datenbank läuft nicht; nach start mit bash scripts/self-host.sh admin --org NAME --email EMAIL die erste Organisation anlegen.'
        return
    fi
    if ! table=$(doctor_sql "SELECT to_regclass('public.alembic_version')"); then
        doctor_report WARN Migration "Datenbankabfrage fehlgeschlagen; $doctor_logs db ausführen und ursprüngliche Konfiguration prüfen."
    elif [[ -z "$table" ]]; then
        doctor_report WARN Migration 'Noch nicht initialisiert; bash scripts/self-host.sh start initialisiert und migriert die Datenbank.'
    elif ! schema=$(doctor_sql 'SELECT version_num FROM alembic_version'); then
        doctor_report WARN Migration "Schema nicht lesbar; $doctor_logs db ausführen und bash scripts/self-host.sh start prüfen."
    elif [[ -z "$schema" ]]; then
        doctor_report WARN Migration 'Noch nicht initialisiert; bash scripts/self-host.sh start initialisiert und migriert die Datenbank.'
    elif [[ ! "$schema" =~ ^[0-9]{4}$ ]]; then
        doctor_report WARN Migration 'Schema unbekannt oder mehrdeutig; alembic_version prüfen, vor manuellen Änderungen ein Backup erstellen.'
    elif ! docker image inspect "$VERWALINO_IMAGE" >/dev/null 2>&1; then
        # Diagnostics must not build or pull missing images.
        doctor_report WARN Migration 'Konfiguriertes Image fehlt; nach Backup mit bash scripts/self-host.sh start bereitstellen und doctor wiederholen.'
    elif ! target=$(image_target) ||
        [[ ! "$target" =~ ^[0-9]{4}$ ]]; then
        doctor_report WARN Migration 'Imageziel nicht lesbar; das konfigurierte Image bereitstellen und doctor wiederholen.'
    elif (( 10#$schema > 10#$target )); then
        doctor_report FEHLER Migration "Datenbank $schema ist neuer als Imageziel $target; passendes neueres Image verwenden, kein Downgrade ausführen."
    elif (( 10#$schema < 10#$target )); then
        doctor_report WARN Migration "Datenbank $schema liegt hinter Imageziel $target; nach Backup bash scripts/self-host.sh start ausführen, start migriert."
    else
        doctor_report OK Migration "Datenbank und Image stehen auf $target; vor einem Versionswechsel ein Backup erstellen."
    fi
    if ! count=$(doctor_sql 'SELECT count(*) FROM organization') || [[ ! "$count" =~ ^[0-9]+$ ]]; then
        doctor_report WARN Organisation "Organisationen nicht lesbar; $doctor_logs db prüfen, dann start und bei Bedarf bash scripts/self-host.sh admin --org NAME --email EMAIL ausführen."
    elif [[ "$count" = 0 ]]; then
        doctor_report WARN Organisation "Noch keine Organisation. Öffnen Sie $(application_url)/setup im Browser und geben Sie den von start ausgegebenen Einrichtungs-Token ein. Ein erneuter Aufruf von start gibt einen neuen Token aus. Alternativ: bash scripts/self-host.sh admin --org NAME --email EMAIL"
    else
        doctor_report OK Organisation "$count Organisation(en) vorhanden; Administratorzugang bei Bedarf mit bash scripts/self-host.sh admin --org NAME --email EMAIL anlegen."
    fi
}

doctor_dns_addresses() {
    if command -v getent >/dev/null; then
        { getent ahosts "$VERWALINO_DOMAIN"; getent hosts "$VERWALINO_DOMAIN"; } 2>/dev/null | awk '{print $1}'
    elif command -v dig >/dev/null; then
        { dig +time=2 +tries=1 +short A "$VERWALINO_DOMAIN"; dig +time=2 +tries=1 +short AAAA "$VERWALINO_DOMAIN"; } 2>/dev/null
    elif command -v host >/dev/null; then
        host -W 2 "$VERWALINO_DOMAIN" 2>/dev/null | awk '/has address|has IPv6 address/ {print $NF}'
    else
        return 2
    fi
}

doctor_public_addresses() {
    local addresses address
    if command -v ip >/dev/null; then
        addresses=$(ip -o addr show scope global 2>/dev/null) || return 0
    elif command -v ifconfig >/dev/null; then
        addresses=$(ifconfig 2>/dev/null) || return 0
    else
        return 0
    fi
    while IFS= read -r address; do
        address="${address%/*}"; address="${address%%%*}"
        case "$address" in
            0.*|10.*|127.*|169.254.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*|100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) continue ;;
        esac
        if [[ "$address" =~ ^[0-9]+\. && "${address%%.*}" -lt 224 ]] || [[ "$address" =~ ^[23][0-9a-fA-F]{3}: ]]; then
            printf '%s\n' "$address"
        fi
    done < <(printf '%s\n' "$addresses" | awk '{for (i=1;i<NF;i++) if ($i=="inet" || $i=="inet6") print $(i+1)}')
}

doctor_dns() {
    local resolved addresses public address matches=0 total=0
    if [[ "$doctor_domain_valid" != 1 ]]; then
        doctor_report WARN DNS 'Domain ungültig; VERWALINO_DOMAIN in der privaten Konfiguration korrigieren und DNS erneut prüfen.'
        doctor_report WARN DNS-Ziel 'Domain ungültig; zuerst Domain korrigieren, dann A/AAAA mit den öffentlichen Hostadressen vergleichen.'
        return
    fi
    resolved=$(doctor_dns_addresses) || :
    addresses=$(printf '%s\n' "$resolved" | awk '/^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$|^[0-9a-fA-F]*:[0-9a-fA-F:]+$/ {print}' | sort -u)
    if ! command -v getent >/dev/null && ! command -v dig >/dev/null && ! command -v host >/dev/null; then
        doctor_report WARN DNS 'Kein DNS-Werkzeug vorhanden; getent, dig oder host installieren und doctor erneut ausführen.'
    elif [[ -z "$addresses" ]]; then
        doctor_report FEHLER DNS 'Keine A/AAAA-Adresse gefunden; DNS-Einträge der konfigurierten Domain anlegen bzw. korrigieren.'
    else
        doctor_report OK DNS 'A/AAAA-Auflösung vorhanden; bei Änderungen DNS-Einträge erneut mit doctor prüfen.'
    fi
    public=$(doctor_public_addresses)
    if [[ -z "$public" || -z "$addresses" ]]; then
        doctor_report WARN DNS-Ziel 'Öffentliche Hostadresse oder DNS-Ziel nicht bestimmbar (z. B. NAT/Docker Desktop); A/AAAA im DNS manuell mit der öffentlichen Serveradresse vergleichen.'
        return
    fi
    while IFS= read -r address; do
        total=$((total + 1))
        case $'\n'"$public"$'\n' in *$'\n'"$address"$'\n'*) matches=$((matches + 1)) ;; esac
    done <<< "$addresses"
    if [[ "$matches" = 0 ]]; then
        doctor_report WARN DNS-Ziel 'DNS zeigt auf keine öffentliche Schnittstellenadresse dieses Hosts; Proxy (z. B. Cloudflare), NAT/Elastic IP oder /etc/hosts können dies erklären. A/AAAA und öffentliches Ziel manuell prüfen.'
    elif [[ "$matches" != "$total" ]]; then
        doctor_report WARN DNS-Ziel 'Nicht alle DNS-Adressen passen zum Host; insbesondere veraltete AAAA-Einträge korrigieren oder entfernen.'
    else
        doctor_report OK DNS-Ziel 'DNS-Adressen passen zu öffentlichen Hostadressen; externe Erreichbarkeit zusätzlich von außerhalb prüfen.'
    fi
}

# macOS has no timeout command. Bound the TLS handshake without adding a dependency.
doctor_timeout() (
    "$@" &
    local process=$! timer status=0
    (
        sleep 8 &
        local sleeper=$!
        trap 'kill "$sleeper" 2>/dev/null; exit 0' TERM INT
        wait "$sleeper"
        kill "$process" 2>/dev/null
    ) >/dev/null 2>&1 &
    timer=$!
    wait "$process" || status=$?
    kill "$timer" 2>/dev/null || :
    wait "$timer" 2>/dev/null || :
    return "$status"
)

doctor_https() {
    local port certificate
    if validate_domain "$VERWALINO_DOMAIN"; then
        doctor_domain_valid=1
        doctor_report OK Domain 'DNS-Hostname gültig; bei Domainwechsel Konfiguration und DNS gemeinsam prüfen.'
    else
        doctor_report FEHLER Domain 'Ungültiger DNS-Hostname; VERWALINO_DOMAIN ohne Schema, Port oder Großbuchstaben eintragen.'
    fi
    doctor_dns
    for port in 80 443; do
        doctor_port "$port" caddy "$port"
        if [[ "$doctor_not_started" = 1 ]]; then continue; fi
        if ! command -v nc >/dev/null; then
            doctor_report WARN "Erreichbarkeit $port" "Verbindung nicht prüfbar; nc installieren und nc -z -w 2 127.0.0.1 $port ausführen."
        elif nc -z -w 2 127.0.0.1 "$port" >/dev/null 2>&1; then
            doctor_report OK "Erreichbarkeit $port" 'Lokal erreichbar; Firewall und Weiterleitung zusätzlich von außerhalb prüfen.'
        else
            doctor_report WARN "Erreichbarkeit $port" 'Lokal nicht erreichbar; bash scripts/self-host.sh start ausführen, danach Portfreigaben und Firewall prüfen.'
        fi
    done
    # Before the first start there is no Caddy to reach and no certificate to read.
    if [[ "$doctor_not_started" = 1 ]]; then return; fi
    if [[ "$doctor_caddy_state" != running ]]; then
        doctor_report WARN Zertifikat 'Caddy läuft nicht; bash scripts/self-host.sh start ausführen und Zertifikatsausstellung abwarten.'
    elif [[ "$doctor_domain_valid" != 1 ]] || ! certificate=$(compose exec -T caddy find /data/caddy/certificates -type f -name "$VERWALINO_DOMAIN.crt" 2>/dev/null) || [[ -z "$certificate" ]]; then
        doctor_report WARN Zertifikat "Kein Domainzertifikat lesbar; DNS und Portfreigaben prüfen, dann $doctor_logs caddy ausführen und Ausstellung abwarten."
    else
        doctor_report OK Zertifikat "Domainzertifikat im Caddy-Datenvolume vorhanden; bei TLS-Problemen $doctor_logs caddy ausführen."
    fi
    if [[ "$doctor_domain_valid" != 1 ]] || ! command -v openssl >/dev/null ||
        ! certificate=$(doctor_timeout openssl s_client -connect 127.0.0.1:443 -servername "$VERWALINO_DOMAIN" -showcerts < /dev/null 2>/dev/null) ||
        ! printf '%s\n' "$certificate" | openssl x509 -noout -enddate >/dev/null 2>&1; then
        doctor_report WARN Zertifikatslaufzeit 'TLS-Zertifikat nicht prüfbar; OpenSSL installieren, Caddy starten und Verbindung zu 127.0.0.1:443 mit der Domain als SNI prüfen.'
    elif ! printf '%s\n' "$certificate" | openssl x509 -checkend 1209600 -noout >/dev/null 2>&1; then
        doctor_report WARN Zertifikatslaufzeit "Zertifikat läuft innerhalb von 14 Tagen ab oder ist abgelaufen; DNS/Ports und Erneuerungsfehler mit $doctor_logs caddy prüfen."
    else
        doctor_report OK Zertifikatslaufzeit 'Zertifikat noch mindestens 14 Tage gültig; automatische Erneuerung in den Caddy-Protokollen beobachten.'
    fi
}

doctor_proxy() {
    local url response missing
    url="$(application_url)/api/health/live"
    if ! command -v curl >/dev/null; then
        doctor_report WARN Reverse-Proxy "Installieren Sie curl, um die öffentliche Adresse $url und ihre Sicherheitsheader zu prüfen."
        return
    fi
    # Keep only headers from the final response, even if curl includes an HTTP CONNECT response.
    if ! response=$(curl --disable --silent --max-time 8 --proto '=https' --output /dev/null --dump-header - "$url") ||
        ! missing=$(awk -F: '
            { sub(/\r$/, "") }
            /^HTTP\// {
                split($0, status_line, " ")
                status = status_line[2]
                split("", present)
                in_headers = 1
                next
            }
            /^$/ { in_headers = 0 }
            in_headers && /:[ \t]*[^ \t]/ { present[tolower($1)] = 1 }
            END {
                if (status != 200) exit 1
                count = split("Strict-Transport-Security Content-Security-Policy X-Content-Type-Options", required, " ")
                for (i = 1; i <= count; i++) {
                    if (!(tolower(required[i]) in present)) {
                        missing = missing separator required[i]
                        separator = ", "
                    }
                }
                print missing
            }
        ' <<< "$response"); then
        doctor_report WARN Reverse-Proxy "Die öffentliche Adresse $url antwortet nicht mit HTTP 200. Prüfen Sie Ihren Reverse-Proxy."
    elif [[ -n "$missing" ]]; then
        doctor_report WARN Reverse-Proxy "Bei $url fehlen Sicherheitsheader ($missing). Ergänzen Sie diese in Ihrem Reverse-Proxy."
    else
        doctor_report OK Reverse-Proxy "Die öffentliche Adresse $url ist erreichbar und liefert die geprüften Sicherheitsheader."
    fi
}

doctor() {
    local doctor_ok=0 doctor_warn=0 doctor_errors=0 docker_present=0 daemon_ready=0 compose_ready=0
    local config_present=0 config_private=0 config_parsed=0 config_valid=0 doctor_compose_ready=0 doctor_domain_valid=0
    local doctor_db_state='' doctor_app_state='' doctor_caddy_state='' doctor_db_id='' doctor_app_id='' doctor_caddy_id=''
    local doctor_db_read=0 doctor_app_read=0 doctor_caddy_read=0 doctor_db_health='' doctor_app_health='' doctor_caddy_health=''
    local doctor_not_started=0 services=(db app) service read_key state_key
    local version docker_root='' doctor_logs
    doctor_logs="docker compose --project-name verwalino --env-file \"$CONFIG\" -f \"$ROOT/infra/docker-compose.yml\" logs --tail 100"
    if command -v docker >/dev/null; then
        docker_present=1
        doctor_report OK Docker 'Docker vorhanden; bei Problemen Docker-Daemon und Kontext prüfen.'
    else
        doctor_report FEHLER Docker 'Docker fehlt; Docker Engine ab Version 24 oder Docker Desktop installieren.'
    fi
    if [[ "$docker_present" = 1 ]] && docker info >/dev/null 2>&1; then
        daemon_ready=1
        doctor_report OK Docker-Daemon 'Docker-Daemon erreichbar; diesen Docker-Kontext für start beibehalten.'
    else
        doctor_report FEHLER Docker-Daemon 'Docker-Daemon nicht erreichbar; Docker starten und Zugriffsrechte sowie docker context prüfen.'
    fi
    if [[ "$daemon_ready" = 1 ]] && version=$(docker info -f '{{.ServerVersion}}' 2>/dev/null) && doctor_version_at_least "$version" 24 0; then
        doctor_report OK Docker-Version 'Docker mindestens Version 24; bei Aktualisierungen die Mindestversion beibehalten.'
    else
        doctor_report FEHLER Docker-Version 'Docker-Version unbekannt oder älter als 24; Daemonzugriff herstellen bzw. Docker aktualisieren.'
    fi
    if [[ "$docker_present" = 1 ]] && version=$(docker compose version --short 2>/dev/null) && doctor_version_at_least "$version" 2 24; then
        compose_ready=1
        doctor_report OK Compose 'Compose mindestens 2.24; dieses Compose-Plugin für start verwenden.'
    else
        doctor_report FEHLER Compose 'Compose ab 2.24 fehlt; Docker-Compose-Plugin installieren oder aktualisieren.'
    fi
    if config_filename_valid && [[ ! -L "$CONFIG" && -f "$CONFIG" ]]; then
        config_present=1
        doctor_report OK Konfiguration 'Private Konfigurationsdatei vorhanden; Originaldatei separat sichern.'
    else
        doctor_report FEHLER Konfiguration 'Konfiguration fehlt oder ist unsicher; bei neuer Installation init ausführen, sonst Originaldatei als reguläre .env.*-Datei wiederherstellen (kein Symlink).'
    fi
    if [[ "$config_present" = 1 ]] && private_config_mode 2>/dev/null; then
        config_private=1
        doctor_report OK Dateirechte 'Modus 0600 oder 0400; private Zugriffsrechte beibehalten.'
    else
        doctor_report FEHLER Dateirechte "Private reguläre Datei wiederherstellen und chmod 600 \"$CONFIG\" ausführen; kein Gruppen- oder Weltzugriff."
    fi
    if [[ "$config_present" = 1 ]] && (read_config) >/dev/null 2>&1; then
        read_config
        config_parsed=1
    fi
    if [[ "$config_parsed" = 1 ]] && (validate_settings) >/dev/null 2>&1; then
        config_valid=1
        config_environment
        doctor_report OK Einstellungen 'Konfiguration vollständig und gültig; Passwörter und Schlüssel beim Bearbeiten beibehalten.'
        if [[ -n "$HV_SMTP_HOST" && -n "$HV_SMTP_FROM" ]]; then
            printf 'Mail: konfiguriert (%s:%s, %s)\n' "$HV_SMTP_HOST" "${HV_SMTP_PORT:-587}" "${HV_SMTP_SECURITY:-starttls}"
        else
            printf 'Mail: aus\n'
        fi
    else
        doctor_report FEHLER Einstellungen 'Konfiguration unvollständig oder ungültig; Originaldatei wiederherstellen bzw. Werte gemäß DEPLOY.md korrigieren, bestehende Passwörter und Schlüssel nicht neu erzeugen.'
    fi
    if [[ "$daemon_ready" = 1 ]]; then docker_root=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null) || docker_root=''; fi
    doctor_disk 'Speicher Docker' "$docker_root"
    doctor_disk 'Speicher Checkout' "$ROOT"
    if [[ "$config_valid" = 1 && "$config_private" = 1 && "$daemon_ready" = 1 && "$compose_ready" = 1 ]]; then doctor_compose_ready=1; fi
    if [[ "$config_parsed" = 1 && "$VERWALINO_MODE" = https ]]; then services+=(caddy); fi
    # An installation none of whose containers exists has nothing running to check: one finding replaces the warning per
    # container and the checks that need a running stack. An unreadable status is not "no container".
    doctor_not_started=1
    for service in "${services[@]}"; do
        doctor_container_read "$service"
        read_key="doctor_${service}_read" state_key="doctor_${service}_state"
        [[ "${!read_key}" = 1 && -z "${!state_key}" ]] || doctor_not_started=0
    done
    if [[ "$doctor_not_started" = 1 ]]; then
        doctor_report OK Installation 'Keine Container vorhanden (vor dem ersten Start oder nach dem Entfernen der Container); mit bash scripts/self-host.sh start starten, danach doctor erneut ausführen.'
    else
        for service in "${services[@]}"; do doctor_container "$service"; done
    fi
    doctor_proxy_subnet
    if [[ "$config_valid" = 1 && ("$VERWALINO_MODE" = local || "$VERWALINO_MODE" = proxy) ]]; then
        doctor_port "$VERWALINO_PORT" app 8000
    elif [[ "$config_parsed" != 1 ]]; then
        doctor_report WARN Port 'Installationsmodus oder Port nicht lesbar; private Konfiguration wiederherstellen und doctor erneut ausführen.'
    fi
    if [[ "$doctor_not_started" != 1 ]]; then doctor_database; fi
    if [[ "$config_parsed" = 1 && "$VERWALINO_MODE" = https ]]; then
        doctor_https
    elif [[ "$config_valid" = 1 && "$config_private" = 1 && "$VERWALINO_MODE" = proxy && "$doctor_not_started" != 1 ]]; then
        doctor_proxy
    fi
    printf 'Zusammenfassung: %s OK, %s WARN, %s FEHLER.\n' "$doctor_ok" "$doctor_warn" "$doctor_errors"
    [[ "$doctor_errors" = 0 ]]
}

database_sql() {
    compose exec -T db psql -X --set ON_ERROR_STOP=1 -U app_migrator -d postgres -Atc "$1"
}

database_state() {
    database_sql "SELECT name || '=' || CASE WHEN EXISTS (SELECT 1 FROM pg_database WHERE datname=name) THEN 'present' ELSE 'absent' END FROM (VALUES ('hausverwaltung'), ('hausverwaltung_restore'), ('hausverwaltung_previous')) AS databases(name)"
}

restore_database_ready() {
    local previous
    previous=$(database_sql "SELECT 1 FROM pg_database WHERE datname='hausverwaltung_previous'") || return $?
    [[ -z "$previous" ]] || {
        printf 'hausverwaltung_previous ist bereits vorhanden. Starten Sie die App nicht. Prüfen Sie vor der Wiederherstellung hausverwaltung_previous, hausverwaltung und alle Verzeichnisse .restore-*. Falls die aktive Datenbank fehlt, benennen Sie hausverwaltung_previous wieder in hausverwaltung um. Entfernen Sie hausverwaltung_previous erst, wenn Sie geprüft haben, welche Daten Sie behalten möchten. Prüfen Sie die aktiven Daten, entfernen Sie danach alle verbliebenen Verzeichnisse .restore-* und führen Sie anschließend „restore“ oder „update“ erneut aus.\n' >&2
        return 1
    }
}

recover_restore() {
    local state documents_state rollback_failed=0 restored_live=0
    state=$(database_state) || state=unknown
    # Query actual names: interruption can happen after SQL committed but before
    # the shell received its exit code. Never discard either database here.
    if [[ "$state" = *'hausverwaltung_previous=present'* ]]; then
        if [[ "$state" = *'hausverwaltung=present'* ]]; then
            if [[ "$state" = *'hausverwaltung_restore=absent'* ]] && \
                database_sql 'ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore'; then
                :
            else
                rollback_failed=1
            fi
        fi
        if [[ "$rollback_failed" = 0 ]]; then
            database_sql 'ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung' || rollback_failed=1
        fi
        if [[ "$RESTORE_DOCUMENTS_STARTED" = 1 ]]; then
            archive_tool rollback-documents || rollback_failed=1
        fi
    elif [[ "$state" = *'hausverwaltung=present'* && "$state" = *'hausverwaltung_restore=absent'* ]]; then
        if [[ "$RESTORE_LIVE_EXISTED" = 1 || "$RESTORE_SWAP_FINISHED" = 1 ]]; then
            restored_live=1
        else
            # With no original database, an incomplete swap can still return
            # to the initial absent-live state without discarding restored data.
            database_sql 'ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore' || rollback_failed=1
            if [[ "$RESTORE_DOCUMENTS_STARTED" = 1 ]]; then
                archive_tool rollback-documents || rollback_failed=1
            fi
        fi
    elif [[ "$state" = unknown ]]; then
        rollback_failed=1
    fi
    # Recovery must finish even if diagnostics cannot be written (closed stderr
    # or a disconnected pipeline). The EXIT trap ignores PIPE and disables -e.
    printf 'Wiederherstellung bei der Umstellung fehlgeschlagen. Starten Sie die App nicht.\n' >&2 || true
    state=$(database_state) || state=unbekannt
    printf 'Zustand der Installation:\n%s\n' "$state" >&2 || true
    documents_state=$(archive_tool document-state) || documents_state='unbekannt. Prüfen Sie /data/documents/.restore-*/documents und /data/documents/.restore-*/previous'
    printf 'documents=%s\n' "$documents_state" >&2 || true
    if [[ "$restored_live" = 1 ]]; then
        if [[ "$RESTORE_LIVE_EXISTED" = 1 ]]; then
            printf 'Die bisherige Datenbank wurde bereits gelöscht. Die wiederhergestellten Daten bleiben aktiv.\n' >&2 || true
        else
            printf 'Es gab keine vorherige Datenbank. Die wiederhergestellten Daten bleiben aktiv.\n' >&2 || true
        fi
        printf 'Prüfen Sie die aktive Datenbank und die Dokumente. Entfernen Sie danach das oben angegebene Verzeichnis .restore-<id> und führen Sie anschließend aus: bash scripts/self-host.sh start\n' >&2 || true
        return
    fi
    if [[ "$RESTORE_LIVE_EXISTED" = 0 ]]; then
        printf 'Es gab keine vorherige Datenbank. Die wiederhergestellte Datenbank bleibt unter dem oben angegebenen Namen erhalten. Starten Sie die App erst wieder, wenn Sie die Wiederherstellung geprüft haben.\n' >&2 || true
    fi
    if [[ "$rollback_failed" = 1 ]]; then
        printf 'Automatisches Zurücksetzen fehlgeschlagen. Prüfen Sie vor der manuellen Wiederherstellung den oben angegebenen Zustand genau.\n' >&2 || true
    fi
    printf '%s\n' \
        'SQL zur Wiederherstellung (psql -X --set ON_ERROR_STOP=1 -U app_migrator -d postgres im Dienst db):' \
        'Wenn hausverwaltung_previous und hausverwaltung vorhanden sind und hausverwaltung_restore fehlt: ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore;' \
        'Danach, wenn hausverwaltung_previous vorhanden ist und hausverwaltung fehlt: ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung;' \
        'Verschieben Sie alle bereits eingespielten Dokumenteinträge zurück in das oben angegebene Zwischenverzeichnis für Dokumente und dann die bisherigen Einträge zurück nach /data/documents. Behalten Sie alle Verzeichnisse .restore-*, bis Sie die Wiederherstellung geprüft haben.' \
        'Prüfen Sie die Datenbank und die Dokumente. Entfernen Sie danach die temporäre Datenbank hausverwaltung_restore und das verbliebene Verzeichnis .restore-*, bevor Sie das Archiv erneut einspielen.' >&2 || true
}

backup() {
    local out="$ROOT/backups" archive schema
    if [[ "$#" != 0 ]]; then
        [[ "$#" = 2 && "$1" = --out && -n "$2" ]] || fail 'Aufruf: backup [--out DIR]'
        out="$2"
    fi
    command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um den Fingerabdruck der Konfiguration zu berechnen.'
    umask 077
    [[ "$LOCKED" = 1 ]] || lock_config
    [[ -d "$out" ]] || mkdir -p -m 700 "$out"
    out=$(cd "$out" && pwd -P)
    [[ "$out" != "$(cd "$ROOT" && pwd -P)" ]] || fail 'Das Wurzelverzeichnis der Installation ist als Ziel für das Backup unzulässig.'
    [[ -n "$LEGACY_DOCUMENTS_VOLUME" ]] || refuse_legacy_volumes
    archive="$out/verwalino-backup-$(date -u +%Y%m%dT%H%M%SZ).tar"
    TMP_DIR=$(mktemp -d "$out/.verwalino-backup.XXXXXX")
    # The installer lock excludes migrations; pg_dump takes a consistent online
    # snapshot. Documents are copied afterwards and may include later uploads.
    schema=$(compose exec -T db psql -X --set ON_ERROR_STOP=1 -U app_migrator -d hausverwaltung \
        -Atc 'SELECT version_num FROM alembic_version')
    [[ "$schema" =~ ^[0-9]{4}$ ]] || fail 'Die aktuelle Version des Datenbankschemas fehlt oder ist nicht eindeutig.'
    compose exec -T db pg_dump -U app_migrator -d hausverwaltung -Fc > "$TMP_DIR/db.dump"
    if [[ -n "$LEGACY_DOCUMENTS_VOLUME" ]]; then
        legacy_archive_pack "$schema" "$VERWALINO_IMAGE" "$(config_fingerprint)"
    else
        archive_tool pack "$schema" "$VERWALINO_IMAGE" "$(config_fingerprint)"
    fi
    # Same-filesystem publication never overwrites another backup in this second.
    if ! ln "$TMP_DIR/archive.tar" "$archive" 2>/dev/null; then
        [[ ! -e "$archive" ]] || fail 'Das Backup-Ziel ist bereits vorhanden. Es wurde nichts überschrieben.'
        # Rootless/user-namespace ownership can forbid linking a readable file.
        # Copy privately, then publish the caller-owned copy without overwriting.
        cp "$TMP_DIR/archive.tar" "$TMP_DIR/publication.tar" || fail 'Das Backup konnte nicht zur Bereitstellung kopiert werden.'
        ln "$TMP_DIR/publication.tar" "$archive" || fail 'Das Backup-Ziel ist bereits vorhanden. Es wurde nichts überschrieben.'
    fi
    printf 'Backup: %s (%s Bytes)\n' "$archive" "$(wc -c < "$archive" | tr -d ' ')"
    BACKUP_ARCHIVE="$archive"
    BACKUP_SCHEMA="$schema"
}

writers_stopped() {
    local running
    running=$(compose ps --all --status running --status restarting --status paused --quiet app declaration-worker migrate bootstrap inbox-worker) || return 1
    [[ -z "$running" ]]
}

restore() {
    # Explicit cleanup also works when rollback runs inside Bash 3.2's EXIT trap.
    local TMP_DIR='' RESTORE_DB=0 RESTORE_SCRATCH=0 RESTORE_WINDOW=0 RESTORE_ACTIVE=0 status=0
    local RESTORE_DOCUMENTS_STARTED=0 RESTORE_LIVE_EXISTED=0 RESTORE_SWAP_FINISHED=0
    restore_data "$@" || status=$?
    # Standalone restore cleans up before EXIT too; a closed diagnostic pipe
    # must not interrupt recovery or bypass the outer lock cleanup.
    trap '' PIPE HUP INT TERM
    restore_cleanup "$status" || :
    return "$status"
}

restore_data() {
    local file="${1:-}" yes=0 target confirmation schema restored_schema live
    [[ -n "$file" && -f "$file" ]] || { printf 'Aufruf: restore FILE [--yes]\n' >&2; return 1; }
    shift
    if [[ "$#" != 0 ]]; then
        [[ "$#" = 1 && "$1" = --yes ]] || { printf 'Aufruf: restore FILE [--yes]\n' >&2; return 1; }
        yes=1
    fi
    command -v openssl >/dev/null || { printf 'OpenSSL ist erforderlich, um den Fingerabdruck der Konfiguration zu berechnen.\n' >&2; return 1; }
    umask 077
    [[ "$LOCKED" = 1 ]] || lock_config || return $?
    refuse_legacy_volumes
    prepare_data_directory
    writers_stopped || { printf 'Die Installation läuft. Führen Sie zuerst aus: bash scripts/self-host.sh stop\n' >&2; return 1; }
    TMP_DIR=$(mktemp -d "$(dirname "$CONFIG")/.env.verwalino-restore.XXXXXX") || return $?
    # Work on a private copy so a changed input cannot bypass verification.
    cp "$file" "$TMP_DIR/archive.tar" || return $?
    target=$(archive_tool target) || return $?
    [[ "$target" =~ ^[0-9]{4}$ ]] || { printf 'Die Zielversion des Datenbankschemas für das Image konnte nicht gelesen werden.\n' >&2; return 1; }
    schema=$(archive_tool verify "$target" "$(config_fingerprint)") || return $?
    archive_tool check-documents || return $?
    if [[ "$yes" = 0 ]]; then
        printf 'Die Datenbank der Anwendung und alle Dokumente werden ersetzt. Geben Sie zur Bestätigung „restore“ ein: ' >&2
        IFS= read -r confirmation || { printf 'Wiederherstellung abgebrochen. Verwenden Sie für die Wiederherstellung ohne Rückfrage --yes.\n' >&2; return 1; }
        [[ "$confirmation" = restore ]] || { printf 'Wiederherstellung abgebrochen.\n' >&2; return 1; }
    fi
    # Set before startup so cleanup stops db even after a readiness failure.
    RESTORE_DB=1
    RESTORE_ACTIVE=1
    compose up -d --wait --wait-timeout 120 db || return $?
    restore_database_ready || return $?
    compose exec -T db pg_restore --list < "$TMP_DIR/db.dump" > /dev/null || return $?
    compose exec -T db createdb -U app_migrator -T template0 hausverwaltung_restore || return $?
    RESTORE_SCRATCH=1
    compose exec -T db pg_restore -U app_migrator -d hausverwaltung_restore \
        --exit-on-error --single-transaction < "$TMP_DIR/db.dump" || return $?
    restored_schema=$(compose exec -T db psql -X --set ON_ERROR_STOP=1 -U app_migrator -d hausverwaltung_restore \
        -Atc 'SELECT version_num FROM alembic_version') || return $?
    [[ "$restored_schema" = "$schema" ]] || { printf 'Die Version des wiederhergestellten Datenbankschemas stimmt nicht mit dem Manifest überein.\n' >&2; return 1; }
    archive_tool stage-documents || return $?
    live=$(database_sql "SELECT 1 FROM pg_database WHERE datname='hausverwaltung'") || return $?
    if [[ -n "$live" ]]; then RESTORE_LIVE_EXISTED=1; fi
    RESTORE_WINDOW=1
    if [[ "$RESTORE_LIVE_EXISTED" = 1 ]]; then
        database_sql 'ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_previous' || return $?
    fi
    database_sql 'ALTER DATABASE hausverwaltung_restore RENAME TO hausverwaltung' || return $?
    RESTORE_DOCUMENTS_STARTED=1
    archive_tool swap-documents || return $?
    RESTORE_SWAP_FINISHED=1
    if [[ "$RESTORE_LIVE_EXISTED" = 1 ]]; then
        database_sql 'DROP DATABASE hausverwaltung_previous' || return $?
    fi
    archive_tool discard-documents || return $?
    RESTORE_ACTIVE=0
    compose stop db || return $?
    RESTORE_DB=0
    printf 'Datenbank und Dokumente wurden wiederhergestellt. Nächster Schritt: bash scripts/self-host.sh start\n'
}

update_doctor() (
    # Doctor owns its temporary directory, but not the parent's config lock.
    TMP_DIR=''; UPDATE_DIR=''; UPDATE_LOG=''; LOCKED=0
    trap cleanup EXIT
    doctor
)

image_config() {
    local image="$1" destination="$2" permissions
    permissions=$(stat -c '%a' "$CONFIG" 2>/dev/null || stat -f '%Lp' "$CONFIG") || return 1
    # UPDATE_DIR is beside CONFIG: publication is atomic on the same filesystem.
    rm -f "$UPDATE_DIR/config.next" || return 1
    awk -v image="$image" '/^VERWALINO_IMAGE=/ {$0="VERWALINO_IMAGE=" image} {print}' "$CONFIG" > "$UPDATE_DIR/config.next" || return 1
    chmod "$permissions" "$UPDATE_DIR/config.next" || return 1
    mv -f "$UPDATE_DIR/config.next" "$destination"
}

update_candidate() (
    CONFIG="$UPDATE_DIR/.env.candidate"
    export VERWALINO_IMAGE="$1"
    shift
    "$@"
)

app_health() {
    # Compose waits up to 120 seconds for readiness on startup. Also probe both
    # endpoints (including no-op updates), with an eight-second outer bound.
    doctor_timeout compose exec -T app python -c "import urllib.request
for endpoint in ('http://127.0.0.1:8000/api/health/live', 'http://127.0.0.1:8000/api/health/ready'):
    with urllib.request.urlopen(endpoint, timeout=3) as response:
        assert response.status == 200"
}

update_recovery() {
    local service state
    printf 'Zurücksetzen fehlgeschlagen bei „%s“. Zustand der Installation:\n' "$1" >&2
    printf 'Konfiguriertes Image: %s\n' "$(sed -n 's/^VERWALINO_IMAGE=//p' "$CONFIG")" >&2
    for service in app db; do
        if state=$(container_state "$service"); then
            printf 'Containerstatus von %s: %s\n' "$service" "${state:-nicht erstellt}" >&2
        else
            printf 'Containerstatus von %s: unbekannt\n' "$service" >&2
        fi
    done
    printf 'Datenbank und Dokumente: %s. Backup aufbewahrt unter %s\n' "$2" "$BACKUP_ARCHIVE" >&2
    printf 'Wiederherstellung: Starten Sie die App nicht. Beheben Sie den Fehler und prüfen Sie die oben angezeigten Angaben zum Stand der Wiederherstellung (DEPLOY.md, Abschnitt Portable update and recovery). Setzen Sie VERWALINO_IMAGE=%s in der privaten Konfiguration. Schreiben Sie die Datei atomar und behalten Sie die Dateirechte (0600 oder 0400) bei.\n' "$UPDATE_PREVIOUS_IMAGE" >&2
    if [[ -n "$UPDATE_LOCAL_ID" ]]; then
        printf 'Stellen Sie das aufbewahrte lokale Image wieder her: docker image tag %q verwalino:local\n' "$UPDATE_LOCAL_ID" >&2
    fi
    printf 'Danach: VERWALINO_CONFIG=%q bash %q restore %q --yes\n' "$CONFIG" "$ROOT/scripts/self-host.sh" "$BACKUP_ARCHIVE" >&2
    printf 'Erst nach erfolgreicher Wiederherstellung: Starten Sie die bisherige Laufzeitumgebung ohne erneuten Build und ohne Migration:\n' >&2
    # Let Compose read private settings from the file, clearing caller overrides
    # as load_config/config_environment do. Print no secret values.
    printf '%q ' env -u COMPOSE_FILE -u COMPOSE_PROJECT_NAME -u COMPOSE_PROFILES -u COMPOSE_ENV_FILES \
        -u VERWALINO_MODE -u VERWALINO_DOMAIN -u VERWALINO_PORT -u VERWALINO_IMAGE -u VERWALINO_PROXY_SUBNET -u VERWALINO_DATA_DIR \
        -u MIGRATOR_PASSWORD -u APP_RW_PASSWORD -u APP_WORKER_PASSWORD -u APP_REVIEW_PASSWORD -u SESSION_SECRET \
        -u HV_SMTP_HOST -u HV_SMTP_PORT -u HV_SMTP_FROM -u HV_SMTP_SECURITY \
        -u HV_SMTP_USERNAME -u HV_SMTP_PASSWORD -u HV_SMTP_TIMEOUT_SECONDS \
        "${CONFIG_ENVIRONMENT[@]}" \
        docker compose --project-name verwalino --env-file "$CONFIG" -f "$ROOT/infra/docker-compose.yml" --profile ops >&2
    if [[ "$VERWALINO_MODE" = https ]]; then printf '%q ' --profile https >&2; fi
    printf '%q ' up -d --no-build --pull never --wait --wait-timeout 120 db app >&2
    if [[ "$BACKUP_SCHEMA" > 0177 ]]; then printf '%q ' declaration-worker >&2; fi
    if [[ "$VERWALINO_MODE" = https ]]; then printf '%q ' caddy >&2; fi
    printf '\nFühren Sie danach „doctor“ und beide Zustandsprüfungen aus, bevor Sie Schreibzugriffe wieder zulassen.\n' >&2
}

update_rollback() {
    printf 'Update fehlgeschlagen. Das bisherige Image und das Backup werden wiederhergestellt.\n' >&2
    stop_writers && writers_stopped || { update_recovery 'Anhalten der schreibenden Dienste' 'nicht wiederhergestellt. Stellen Sie die Daten nicht wieder her, solange schreibende Dienste laufen'; return 1; }
    image_config "$UPDATE_PREVIOUS_IMAGE" "$CONFIG" || { update_recovery 'Wiederherstellung der Konfiguration' 'nicht wiederhergestellt'; return 1; }
    export VERWALINO_IMAGE="$UPDATE_PREVIOUS_IMAGE"
    if [[ -n "$UPDATE_LOCAL_ID" ]]; then
        docker image tag "$UPDATE_LOCAL_ID" "$UPDATE_PREVIOUS_IMAGE" || { update_recovery 'Wiederherstellung des lokalen Images' 'nicht wiederhergestellt'; return 1; }
    fi
    restore "$BACKUP_ARCHIVE" --yes || { update_recovery restore 'Wiederherstellung des Backup-Stands unvollständig. Möglicherweise sind noch teilweise migrierte Daten vorhanden. Beachten Sie die obigen Meldungen zur Wiederherstellung'; return 1; }
    if ! { compose up -d --wait --wait-timeout 120 db &&
        compose up -d --no-deps --wait --wait-timeout 120 app && app_health &&
        start_declaration_worker_for_schema "$BACKUP_SCHEMA"; }; then
        compose stop app declaration-worker || printf 'Die bisherige App konnte nach der fehlgeschlagenen Bereitschaftsprüfung nicht angehalten werden.\n' >&2
        update_recovery 'Bereitschaftsprüfung der bisherigen App' 'aus dem Backup wiederhergestellt'
        return 1
    fi
    if [[ "$VERWALINO_MODE" = https ]]; then
        compose up -d --no-deps caddy || { update_recovery 'Start des bisherigen Proxys' 'aus dem Backup wiederhergestellt'; return 1; }
    fi
    printf 'Zurückgesetzt auf %s, Daten aus %s\n' "$UPDATE_PREVIOUS_IMAGE" "$BACKUP_ARCHIVE" >&2
}

update_image_cleanup() {
    local retained="$1" tags tag
    tags=$(docker image ls --filter 'reference=verwalino:update-*' --filter 'reference=verwalino:rollback-*' \
        --format '{{.Repository}}:{{.Tag}}') || return $?
    while IFS= read -r tag; do
        case "$tag" in
            verwalino:update-*) docker image rm "$tag" || return $? ;;
            verwalino:rollback-*)
                if [[ -n "$retained" && "$tag" != "$retained" ]]; then docker image rm "$tag" || return $?; fi ;;
        esac
    done <<< "$tags"
}

update_apply() {
    local image="$1" candidate="$2" target="$3" rollback_tag="$4" schema
    # Docker writes to the log, never a terminal pipe that can disappear.
    # Every failure or interruption until acceptance restores the pair.
    UPDATE_ACTIVE=1 UPDATE_PHASE=''
    if [[ "$image" = verwalino:local ]]; then docker image tag "$candidate" "$image"; fi
    image_config "$image" "$CONFIG"
    export VERWALINO_IMAGE="$image"
    compose run --rm --no-deps -T migrate
    compose up -d --no-deps --wait --wait-timeout 120 app
    app_health
    start_declaration_worker_for_schema "$target"
    schema=$(doctor_sql 'SELECT version_num FROM alembic_version')
    [[ "$schema" = "$target" ]] || fail 'Die migrierte Datenbank entspricht nicht der Zielversion des Datenbankschemas für das neue Image.'
    UPDATE_ACTIVE=0
    if [[ "$VERWALINO_MODE" = https ]]; then compose up -d --no-deps caddy; fi
    printf 'Aktualisiert: %s → %s, Migrationen: %s → %s, Backup aufbewahrt unter %s\n' "$UPDATE_PREVIOUS_IMAGE" "$image" "$BACKUP_SCHEMA" "$schema" "$BACKUP_ARCHIVE"
    if [[ -n "$rollback_tag" || "$image" = verwalino:local ]]; then
        update_image_cleanup "$rollback_tag" || printf 'WARN Update abgeschlossen, aber die lokalen Image-Tags konnten nicht bereinigt werden. Prüfen Sie die Tags verwalino:update-* und rollback-*.\n' >&2
    fi
    update_doctor || fail 'Update abgeschlossen, aber „doctor“ hat Fehler gemeldet. Prüfen Sie die Befunde, bevor Sie die Installation wieder nutzen.'
}

update() {
    local image='' yes=0 confirmation candidate target schema state database rollback_tag='' log
    while [[ "$#" -gt 0 ]]; do
        case "$1" in
            --image)
                [[ "$#" -ge 2 && -n "$2" && -z "$image" ]] || fail 'Aufruf: update [--image REGISTRY/IMAGE@sha256:DIGEST] [--yes]'
                image="$2"; shift 2 ;;
            --yes) yes=1; shift ;;
            *) fail 'Aufruf: update [--image REGISTRY/IMAGE@sha256:DIGEST] [--yes]' ;;
        esac
    done
    if [[ -z "$image" ]]; then
        [[ "$VERWALINO_IMAGE" = verwalino:local ]] || fail '„update“ benötigt --image mit einem ausdrücklich angegebenen SHA-256-Digest.'
        image=verwalino:local
    fi
    validate_image "$image" || fail 'Verwenden Sie das lokal gebaute Image oder geben Sie ein Image mit SHA-256-Digest an.'
    command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um den Fingerabdruck der Konfiguration zu berechnen.'
    lock_config
    load_config
    refuse_legacy_volumes
    if ! update_doctor; then
        state=$(container_state app) || state=''
        if [[ "$state" = restarting\|* || "$state" = running\|unhealthy\|* ]]; then
            fail 'Update abgelehnt: Die App startet gerade neu oder ist nicht betriebsbereit. Führen Sie bash scripts/self-host.sh stop und danach „update“ aus.'
        fi
        fail 'Update abgelehnt: „doctor“ hat Fehler gemeldet.'
    fi
    UPDATE_PREVIOUS_IMAGE="$VERWALINO_IMAGE"
    if [[ "$image" = "$VERWALINO_IMAGE" && "$image" != verwalino:local ]]; then
        state=$(container_state app)
        if [[ "$state" = running\|* ]]; then
            app_health || fail 'Die Zustandsprüfungen des aktuellen Images sind fehlgeschlagen. Es wurde kein Update versucht.'
            printf 'Kein Update erforderlich. Die Installation verwendet bereits %s und ist betriebsbereit.\n' "$image"
        else
            printf 'Kein Update erforderlich. Die Installation verwendet bereits %s. Die App ist angehalten. Führen Sie „start“ aus.\n' "$image"
        fi
        return
    fi
    if [[ "$yes" = 0 ]]; then
        printf 'Das Update hält die App vor dem Backup an. Beim Zurücksetzen werden die Daten durch den Stand dieses Backups ersetzt. Pausieren Sie externe Schreibzugriffe. Geben Sie zur Bestätigung „update“ ein: ' >&2
        IFS= read -r confirmation || fail 'Update abgebrochen. Verwenden Sie für ein Update ohne Rückfrage --yes.'
        [[ "$confirmation" = update ]] || fail 'Update abgebrochen.'
    fi
    umask 077
    UPDATE_DIR=$(mktemp -d "$(dirname "$CONFIG")/.env.verwalino-update.XXXXXX")
    candidate="$image"
    if [[ "$VERWALINO_IMAGE" = verwalino:local ]]; then
        UPDATE_LOCAL_ID=$(docker image inspect --format '{{.Id}}' "$VERWALINO_IMAGE")
        [[ "$UPDATE_LOCAL_ID" =~ ^sha256:[a-f0-9]{64}$ ]] || fail 'Das bisherige lokale Image konnte nicht aufbewahrt werden.'
        rollback_tag="verwalino:rollback-${UPDATE_DIR##*.}"
        docker image tag "$UPDATE_LOCAL_ID" "$rollback_tag"
        printf 'Bisheriges lokales Image aufbewahrt: %s\n' "$UPDATE_LOCAL_ID"
    fi
    if [[ "$image" = verwalino:local ]]; then candidate="verwalino:update-${UPDATE_DIR##*.}"; fi
    image_config "$candidate" "$UPDATE_DIR/.env.candidate"
    if [[ "$image" = verwalino:local ]]; then
        update_candidate "$candidate" compose build app
    else
        update_candidate "$candidate" compose pull app
    fi
    target=$(update_candidate "$candidate" image_target) || fail 'Die Zielversion des Datenbankschemas für das neue Image konnte nicht gelesen werden.'
    [[ "$target" =~ ^[0-9]{4}$ ]] || fail 'Die Zielversion des Datenbankschemas für das neue Image konnte nicht gelesen werden.'
    state=$(container_state db)
    if [[ "$state" != running\|* ]]; then
        compose up -d --wait --wait-timeout 120 db || fail 'Die Datenbank läuft nicht. Führen Sie vor dem Update „start“ oder „doctor“ aus.'
    fi
    schema=$(doctor_sql 'SELECT version_num FROM alembic_version') || fail 'Die Datenbank läuft nicht oder die Abfrage ist fehlgeschlagen. Führen Sie vor dem Update „start“ oder „doctor“ aus.'
    [[ "$schema" =~ ^[0-9]{4}$ ]] || fail 'Die aktuelle Version des Datenbankschemas fehlt oder ist nicht eindeutig.'
    (( 10#$target >= 10#$schema )) || fail 'Update abgelehnt: Migrationen auf ältere Versionen werden nicht unterstützt.'
    state=$(database_state)
    for database in hausverwaltung_previous hausverwaltung_restore; do
        [[ "$state" != *"$database=present"* ]] || fail "$database ist noch vorhanden; Datenbestand und .restore-*-Verzeichnisse prüfen und die Datenbank nach Klärung manuell umbenennen oder entfernen; Update danach erneut starten."
    done
    TMP_DIR="$UPDATE_DIR/preflight"
    mkdir "$TMP_DIR"
    archive_tool check-documents
    UPDATE_PHASE=stopping
    stop_writers || fail 'Die schreibenden Dienste konnten nicht angehalten werden. Konfiguration und Daten sind unverändert. Prüfen Sie vor dem Neustart mit „status“ den Zustand.'
    writers_stopped || fail 'Es sind noch schreibende Dienste aktiv. Das Update wurde vor dem Backup abgelehnt. Prüfen Sie mit „status“ den Zustand.'
    UPDATE_PHASE=stopped
    backup
    mkdir -p -m 700 "$(dirname "$CONFIG")/logs"
    chmod 700 "$(dirname "$CONFIG")/logs"
    # BSD mktemp replaces only a trailing run of X, so the id ends the template and the suffix is added by renaming.
    log=$(mktemp "$(dirname "$CONFIG")/logs/update-$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")
    mv "$log" "$log.log"
    UPDATE_LOG="$log.log"
    trap '' PIPE
    printf 'Update-Protokoll: %s\n' "$UPDATE_LOG" 2>/dev/null || true
    exec 3>&2
    update_apply "$image" "$candidate" "$target" "$rollback_tag" >> "$UPDATE_LOG" 2>&1
    # A closed terminal must not replace the update/rollback status with EPIPE.
    cat "$UPDATE_LOG" 2>/dev/null || true
    UPDATE_LOG=''
    exec 3>&-
}

init_config() {
    local explicit="$#" option key
    VERWALINO_MODE=local VERWALINO_DOMAIN='' VERWALINO_PORT=18080
    VERWALINO_IMAGE=verwalino:local VERWALINO_PROXY_SUBNET=172.30.97.0/28
    while [[ "$#" -gt 0 ]]; do
        option="$1"
        [[ "$#" -ge 2 ]] || fail 'Für eine Option von „init“ fehlt ein Wert.'
        case "$option" in
            --https|--proxy)
                [[ "$VERWALINO_MODE" = local || "$VERWALINO_MODE" = "${option#--}" ]] ||
                    fail 'Die Optionen --https und --proxy schließen sich gegenseitig aus.'
                VERWALINO_MODE="${option#--}"
                VERWALINO_DOMAIN="$2" ;;
            --port) VERWALINO_PORT="$2" ;;
            --image) VERWALINO_IMAGE="$2" ;;
            --proxy-subnet) VERWALINO_PROXY_SUBNET="$2" ;;
            *) fail 'Unbekannte Option für „init“.' ;;
        esac
        shift 2
    done
    validate_settings
    [[ ! -L "$CONFIG" ]] || fail 'Die Konfigurationsdatei darf kein symbolischer Link sein.'
    if [[ -e "$CONFIG" ]]; then
        [[ "$explicit" = 0 ]] || fail 'Die Konfiguration ist bereits vorhanden. „init“ ändert keine bestehende Installation.'
        load_config
        printf 'Vorhandene Konfiguration bleibt unverändert: %s\n' "$CONFIG"
        return
    fi
    check_port
    command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um Passwörter und Schlüssel zu erzeugen.'
    [[ -d "$(dirname "$CONFIG")" ]] || fail 'Das Verzeichnis für die Konfigurationsdatei muss bereits vorhanden sein.'
    umask 077
    lock_config
    TMP_DIR=$(mktemp -d "$(dirname "$CONFIG")/.env.verwalino-init.XXXXXX")
    {
        printf '# Private Verwalino-Konfiguration. Sichern Sie diese Datei zusammen mit Ihren Daten.\n'
        for key in VERWALINO_MODE VERWALINO_DOMAIN VERWALINO_PORT VERWALINO_IMAGE VERWALINO_PROXY_SUBNET; do
            printf '%s=%s\n' "$key" "${!key}"
        done
        for key in MIGRATOR_PASSWORD APP_RW_PASSWORD APP_WORKER_PASSWORD APP_REVIEW_PASSWORD SESSION_SECRET; do
            value=$(openssl rand -hex 32) || fail 'Ein Passwort oder Schlüssel konnte nicht erzeugt werden.'
            [[ "$value" =~ ^[a-f0-9]{64}$ ]] || fail 'Ein erzeugtes Passwort oder ein erzeugter Schlüssel hat ein ungültiges Format.'
            printf '%s=%s\n' "$key" "$value"
        done
    } > "$TMP_DIR/config"
    # Hard-link publication fails atomically if another file appeared meanwhile.
    ln "$TMP_DIR/config" "$CONFIG" || fail 'Die Konfigurationsdatei wurde zwischenzeitlich angelegt. Es wurde nichts überschrieben.'
    printf 'Konfiguration erstellt: %s\nNächster Schritt: bash scripts/self-host.sh start\n' "$CONFIG"
}

admin() {
    local org='' email='' name=Administrator from_stdin=0 password confirmation
    while [[ "$#" -gt 0 ]]; do
        case "$1" in
            --org|--email|--name)
                [[ "$#" -ge 2 && -n "$2" ]] || fail 'Für eine Option von „admin“ fehlt ein Wert.'
                case "$1" in --org) org="$2" ;; --email) email="$2" ;; --name) name="$2" ;; esac
                shift 2 ;;
            --password-stdin) from_stdin=1; shift ;;
            *) fail 'Unbekannte Option für „admin“. Geben Sie Passwörter nur im Terminal oder über die Standardeingabe ein.' ;;
        esac
    done
    [[ -n "$org" && -n "$email" ]] || fail 'Geben Sie für „admin“ die Optionen --org und --email an.'
    if [[ "$from_stdin" = 1 ]]; then
        IFS= read -r password || fail 'Geben Sie das Passwort über die Standardeingabe in einer Zeile mit abschließendem Zeilenumbruch ein.'
    else
        [[ -t 0 ]] || fail 'Verwenden Sie für die Einrichtung ohne Terminal --password-stdin.'
        IFS= read -r -s -p 'Administratorpasswort (12–128 Zeichen): ' password
        printf '\n' >&2
        IFS= read -r -s -p 'Passwort wiederholen: ' confirmation
        printf '\n' >&2
        [[ "$password" = "$confirmation" ]] || fail 'Die Passwörter stimmen nicht überein.'
    fi
    # These are byte bounds; the CLI enforces the exact Unicode character policy.
    [[ ${#password} -ge 12 && ${#password} -le 512 ]] || fail 'Das Administratorpasswort muss 12 bis 128 Zeichen enthalten.'
    lock_config
    refuse_legacy_volumes
    printf '%s\n' "$password" | compose run --rm --no-deps -T bootstrap \
        --org "$org" --email "$email" --name "$name" --password-stdin
}

diagnose() {
    local out="${CONFIG%/*}/diagnostics" states destination schema_head
    if [[ "$#" != 0 ]]; then [[ "$#" = 2 && "$1" = --out && -n "$2" ]] || fail 'Verwenden Sie: diagnose [--out DIR].'; out="$2"; fi
    [[ ! -L "$out" ]] || fail 'Das Ausgabeverzeichnis darf kein symbolischer Link sein.'
    umask 077
    if [[ ! -e "$out" ]]; then mkdir -p "$out"; chmod 700 "$out"; fi
    [[ -d "$out" ]] || fail 'Der Ausgabepfad ist kein Verzeichnis.'
    [[ -w "$out" ]] || fail 'Das Ausgabeverzeichnis ist nicht beschreibbar.'
    TMP_DIR=$(mktemp -d "$out/.diagnose.XXXXXX")
    destination="$out/verwalino-diagnostics-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
    states=$(compose ps --all --format json)
    if ! schema_head=$(compose exec -T db psql --no-psqlrc -U app_migrator -d hausverwaltung --set ON_ERROR_STOP=1 -Atc 'SELECT version_num FROM public.alembic_version'); then
        schema_head=''
    fi
    compose logs --no-color --no-log-prefix --tail 2000 app | compose run --rm --no-deps -T --entrypoint python app -m app.diagnostics --containers-json "$states" --schema-head "$schema_head" --image "$VERWALINO_IMAGE" > "$TMP_DIR/bundle"
    ln "$TMP_DIR/bundle" "$destination"
    printf '%s\n' "$destination"
}

prepare_setup() {
    local count token_hash issued
    SETUP_TOKEN=''
    count=$(compose exec -T db psql --no-psqlrc -U app_migrator -d hausverwaltung \
        --set ON_ERROR_STOP=1 -Atc 'SELECT count(*) FROM public.organization')
    [[ "$count" =~ ^[0-9]+$ ]] || fail 'Es konnte nicht geprüft werden, ob die Einrichtung erforderlich ist.'
    [[ "$count" = 0 ]] || return 0
    command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um den Einrichtungs-Token zu erzeugen.'
    SETUP_TOKEN=$(openssl rand -hex 32) || fail 'Der Einrichtungs-Token konnte nicht erzeugt werden.'
    [[ "$SETUP_TOKEN" =~ ^[a-f0-9]{64}$ ]] || fail 'Der erzeugte Einrichtungs-Token hat ein ungültiges Format.'
    token_hash=$(printf '%s' "$SETUP_TOKEN" | openssl dgst -sha256)
    token_hash="${token_hash##* }"
    [[ "$token_hash" =~ ^[a-f0-9]{64}$ ]] || fail 'Der Hashwert des Einrichtungs-Tokens konnte nicht berechnet werden.'
    # Only the digest reaches psql, its arguments or Docker. Recheck under the
    # same organization lock as browser setup and CLI bootstrap before rotating.
    issued=$(printf '%s\n' "BEGIN;
LOCK TABLE public.organization IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO public.setup_token(token_hash)
SELECT decode('$token_hash','hex') WHERE NOT EXISTS(SELECT 1 FROM public.organization)
ON CONFLICT (singleton) DO UPDATE
SET token_hash=EXCLUDED.token_hash,created_at=clock_timestamp(),used_at=NULL
RETURNING singleton;
COMMIT;" | compose exec -T db psql --no-psqlrc -U app_migrator -d hausverwaltung \
        --set ON_ERROR_STOP=1 -qAt)
    [[ "$issued" = t ]] || fail 'Der Einrichtungs-Token wurde nicht ausgegeben. Führen Sie „start“ erneut aus, um die Installation noch einmal zu prüfen.'
}

# The start sequence of the start command and of move-data: prepare, build or pull, migrate, start, print.
start_stack() {
    local app_url data_dir migration_status
    prepare_data_directory
    # A repeat start may own the listening port already. An unrelated
    # listener must fail before pulling, migrating or starting the database.
    if [[ -z "$(compose ps --status running --quiet app)" ]]; then check_port; fi
    if [[ "$VERWALINO_IMAGE" = verwalino:local ]]; then
        compose build app
    else
        compose pull app
    fi
    compose run --rm --no-deps -T --user 0:0 --cap-add CHOWN --entrypoint chown \
        app 10001:10001 /data/documents
    compose up -d --wait --wait-timeout 120 db
    # Do not run migrations alongside an already running writer.
    stop_inbox_worker
    compose stop app declaration-worker
    # Keep both streams intact, including trailing newlines. The EXIT trap removes TMP_DIR.
    TMP_DIR=$(mktemp -d "$(dirname "$CONFIG")/.env.verwalino-migrate.XXXXXX")
    compose run --rm --no-deps -T migrate > "$TMP_DIR/migrate" 2>&1 || {
        migration_status=$?
        cat "$TMP_DIR/migrate" >&2 || true
        exit "$migration_status"
    }
    printf 'Datenbank wurde migriert.\n'
    prepare_setup
    compose up -d --no-deps --wait --wait-timeout 120 app
    start_declaration_worker_for_schema "$(image_target)"
    app_url=$(application_url)
    if [[ "$VERWALINO_MODE" = https ]]; then
        compose up -d --no-deps caddy
        printf 'Verwalino ist bereit: %s (Caddy stellt das TLS-Zertifikat möglicherweise noch aus.)\n' "$app_url"
    else
        printf 'Verwalino ist bereit: %s\n' "$app_url"
    fi
    if [[ "$VERWALINO_MODE" = proxy ]]; then
        printf 'Ziel für Ihren Reverse-Proxy: http://127.0.0.1:%s\n' "$VERWALINO_PORT"
    fi
    data_dir=$(data_directory)
    printf 'Datenverzeichnis: %s\nPostgreSQL: %s/postgres\nDokumente: %s/documents\n' "$data_dir" "$data_dir" "$data_dir"
    if [[ -n "$SETUP_TOKEN" ]]; then
        # The label of the token line stays byte-identical: deploy-server.sh of the release that is
        # being replaced redacts the token by this label, and it is parsed before the new tag is checked out.
        printf 'Einrichtung im Browser: %s/setup\nSetup token: %s\nDer Einrichtungs-Token ist 24 Stunden lang gültig und kann einmal verwendet werden. Ein erneuter Aufruf von start ersetzt ihn.\n' "$app_url" "$SETUP_TOKEN"
        unset SETUP_TOKEN
        printf 'Alternative auf der Kommandozeile: bash scripts/self-host.sh admin --org NAME --email EMAIL\n'
    fi
}

# ---- move-data: from the named volumes of the older releases into the data directory ----

# The program the copy runs with in the installation's own image: any image of a release with named volumes has
# Python, and nothing here depends on code that only a newer image would carry. Actions: probe (checks whether the
# staging directory retains ownership and prints the option for copy and verify if it does not), copy (makes the copy
# directories itself, and refuses one that exists) and verify (both take pairs of source and copy directories),
# place (puts the verified copies in place with one rename each: staging, data directory, names) and clean
# (removes the directories it is given whole, and accepts one that is not there).
move_tool_source() {
    cat <<'PY'
import hashlib
import os
import shutil
import stat
import sys

BLOCK = 1024 * 1024


def probe_ownership(staging):
    os.mkdir(staging, 0o700)
    path = os.path.join(staging, '.ownership-probe')
    with open(path, 'xb'):
        pass
    try:
        before = os.lstat(path)
        uid = 70 if before.st_uid != 70 else 0
        gid = 70 if before.st_gid != 70 else 0
        os.lchown(path, uid, gid)
        after = os.lstat(path)
    finally:
        os.unlink(path)
    if (after.st_uid, after.st_gid) != (uid, gid):
        print('--ignore-owners')


def keep(path, info, keep_owners):
    # Keep numeric ownership when supported, along with modes and times. A link has no mode of its own.
    if keep_owners:
        os.lchown(path, info.st_uid, info.st_gid)
    if not stat.S_ISLNK(info.st_mode):
        os.chmod(path, stat.S_IMODE(info.st_mode))
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)


def copy_tree(source, target, keep_owners):
    for name in sorted(os.listdir(source)):
        origin, destination = os.path.join(source, name), os.path.join(target, name)
        info = os.lstat(origin)
        if stat.S_ISDIR(info.st_mode):
            os.mkdir(destination)
            copy_tree(origin, destination, keep_owners)
        elif stat.S_ISREG(info.st_mode):
            shutil.copyfile(origin, destination)
        elif stat.S_ISLNK(info.st_mode):
            os.symlink(os.readlink(origin), destination)
        else:
            raise SystemExit('Nicht kopierbarer Eintrag (weder Datei noch Verzeichnis noch Link): ' + origin)
        # A directory last: its own times change while its entries are made.
        keep(destination, info, keep_owners)


def signature(path, keep_owners):
    info = os.lstat(path)
    mode = info.st_mode
    owners = (info.st_uid, info.st_gid) if keep_owners else ()
    if stat.S_ISDIR(mode):
        return ('d', *owners, stat.S_IMODE(mode)), 0
    if stat.S_ISLNK(mode):
        return ('l', *owners, os.readlink(path)), 0
    if stat.S_ISREG(mode):
        digest = hashlib.sha256()
        with open(path, 'rb') as stream:
            for block in iter(lambda: stream.read(BLOCK), b''):
                digest.update(block)
        return ('f', *owners, stat.S_IMODE(mode), info.st_size, digest.hexdigest()), info.st_size
    return ('?', stat.S_IFMT(mode)), 0


def compare(source, target, relative, found, totals, keep_owners):
    # found is [number of differences, the first of them]; totals is [entries, bytes] of what was compared.
    left, right = set(os.listdir(source)), set(os.listdir(target))
    for name in sorted(left | right):
        path = relative + name
        if name not in left or name not in right:
            found[0] += 1
            found[1].append(path)
            continue
        origin, copy = os.path.join(source, name), os.path.join(target, name)
        first, size = signature(origin, keep_owners)
        second, _ = signature(copy, keep_owners)
        totals[0] += 1
        totals[1] += size
        if first != second:
            found[0] += 1
            found[1].append(path)
        elif first[0] == 'd':
            compare(origin, copy, path + '/', found, totals, keep_owners)


def main():
    action, *arguments = sys.argv[1:]
    if action == 'probe':
        probe_ownership(*arguments)
        return 0
    if action == 'clean':
        for path in arguments:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.unlink(path)
        return 0
    if action == 'place':
        staging, root, *names = arguments
        # Nothing moves unless every target is still empty (hidden entries count): two installations are never mixed.
        for name in names:
            target = os.path.join(root, name)
            if os.path.lexists(target) and (os.path.islink(target) or not os.path.isdir(target) or os.listdir(target)):
                print('Das Zielverzeichnis ist nicht leer: ' + target, file=sys.stderr)
                return 3
        for name in names:
            os.rename(os.path.join(staging, name), os.path.join(root, name))
        os.rmdir(staging)
        return 0
    keep_owners = arguments[-1:] != ['--ignore-owners']
    if not keep_owners:
        arguments.pop()
    pairs = [(arguments[index], arguments[index + 1]) for index in range(0, len(arguments), 2)]
    if action == 'copy':
        for source, target in pairs:
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            os.mkdir(target)
            copy_tree(source, target, keep_owners)
            keep(target, os.lstat(source), keep_owners)
        return 0
    if action == 'verify':
        found = [0, []]
        for source, target in pairs:
            totals = [0, 0]
            if signature(source, keep_owners)[0] != signature(target, keep_owners)[0]:
                found[0] += 1
                found[1].append('.')
            compare(source, target, '', found, totals, keep_owners)
            print(totals[0], totals[1])
        for path in found[1][:10]:
            print('Unterschied zwischen Volume und Kopie: ' + path, file=sys.stderr)
        if found[0] > 10:
            print('... und %d weitere Unterschiede.' % (found[0] - 10), file=sys.stderr)
        return 1 if found[0] else 0
    raise SystemExit('Unbekannte Aktion: ' + action)


sys.exit(main())
PY
}

# Runs the program above on the data directory, mounted at /to. copy writes below it and reads both volumes;
# verify only reads all of it. Probe, place and clean mount the data directory alone, as root, because a host user
# cannot rename the directory of PostgreSQL (uid 70, mode 0700). The volumes are always mounted read-only.
move_tool() {
    local action="$1" suffix='' mounts
    shift
    if [[ "$action" = verify ]]; then suffix=',readonly'; fi
    mounts=(--mount "type=bind,src=$MOVE_DIRECTORY,dst=/to$suffix")
    if [[ "$action" = copy || "$action" = verify ]]; then
        mounts+=(--mount "type=volume,src=$MOVE_PGDATA,dst=/from/postgres,readonly,volume-nocopy"
                 --mount "type=volume,src=$MOVE_DOCUMENTS,dst=/from/documents,readonly,volume-nocopy")
    fi
    docker run --rm --pull never --network none --read-only --user 0:0 --cap-drop ALL \
        --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER --cap-add FSETID \
        --security-opt no-new-privileges "${mounts[@]}" \
        --entrypoint python "$VERWALINO_IMAGE" -c "$(move_tool_source)" "$action" "$@" < /dev/null
}

# The archive module in the image packs the documents of the named volume, mounted read-only at a path of its
# own: the data directory, still empty, takes no part in the backup of a move.
legacy_archive_pack() {
    local status=0 probe=0
    docker run --rm --pull never --network none --read-only --user 0:0 --cap-drop ALL \
        --cap-add CHOWN --cap-add DAC_OVERRIDE --security-opt no-new-privileges \
        --env "BACKUP_OWNER=$(id -u):$(id -g)" --volume "$TMP_DIR:/backup" \
        --mount "type=volume,src=$LEGACY_DOCUMENTS_VOLUME,dst=/legacy/documents,readonly,volume-nocopy" \
        --entrypoint python "$VERWALINO_IMAGE" -m app.selfhost_backup pack "$@" /backup /legacy/documents \
        < /dev/null || status=$?
    if [[ "$status" != 0 ]]; then
        image_archive_module || probe=$?
        [[ "$probe" != 3 ]] || printf 'Dieses Image unterstützt noch keine Backups. Aktualisieren Sie zuerst das Image.\n' >&2
    fi
    return "$status"
}

database_ready() {
    local attempt=0
    until compose exec -T db pg_isready -q -U app_migrator -d hausverwaltung; do
        attempt=$((attempt + 1))
        (( attempt < 60 )) || return 1
        sleep 2
    done
}

# What an interrupted or failed move leaves behind. The copy is staged in <data>/.move-data and put in place last, so a
# failure or a signal before that removes the staging directory and nothing else: the two directories of the
# installation stay what they were (empty) and the command can be repeated. A hard crash leaves the staging directory
# for the next run to remove. The volumes are never written.
move_cleanup() {
    local status="$1" cleaned=''
    [[ "$status" != 0 && -n "$MOVE_PHASE" ]] || return 0
    if [[ "$MOVE_COPYING" = 1 ]]; then
        if move_tool clean /to/.move-data; then
            MOVE_COPYING=0
            # A failure between the two renames leaves the documents in place; the cleanup never empties them.
            if data_subdirectory_empty "$MOVE_DIRECTORY" postgres && data_subdirectory_empty "$MOVE_DIRECTORY" documents; then
                cleaned=1
            else
                cleaned=2
            fi
        else
            cleaned=0
        fi
    fi
    case "$MOVE_PHASE" in
        checked)
            if [[ "$MOVE_DB_STARTED" = 1 ]]; then compose stop db || printf 'Der Dienst db konnte nicht angehalten werden. Führen Sie aus: bash scripts/self-host.sh stop\n' >&2 || true; fi
            printf 'Abgebrochen, bevor etwas angehalten wurde. Installation, Datenverzeichnis und Docker-Volumes sind unverändert.\n' >&2 || true ;;
        stopped)
            {
                printf 'Abgebrochen, nachdem die Installation angehalten wurde. Die Docker-Volumes wurden nicht verändert. '
                case "$cleaned" in
                    1) printf 'Das Datenverzeichnis ist wieder leer. ' ;;
                    2) printf 'Das Datenverzeichnis enthält Daten (%s/postgres oder %s/documents ist nicht leer); leeren Sie beide Verzeichnisse, bevor Sie move-data wiederholen (DEPLOY.md, Abschnitt Existing installations with named volumes). ' "$MOVE_DIRECTORY" "$MOVE_DIRECTORY" ;;
                    0) printf 'Das Zwischenverzeichnis %s/.move-data konnte nicht entfernt werden; move-data entfernt es beim nächsten Lauf. ' "$MOVE_DIRECTORY" ;;
                    *) printf 'Das Datenverzeichnis wurde nicht verändert. ' ;;
                esac
                printf 'Zurück zum bisherigen Betrieb: Installer und Compose-Datei des bisherigen Releases zurücklegen und bash scripts/self-host.sh start ausführen (DEPLOY.md, Abschnitt Existing installations with named volumes), oder die Ursache beheben und move-data wiederholen.\n'
                if [[ -n "$BACKUP_ARCHIVE" ]]; then printf 'Backup: %s\n' "$BACKUP_ARCHIVE"; fi
            } >&2 || true ;;
        copied)
            printf 'Die Kopie in %s ist geprüft und bleibt dort; die Docker-Volumes wurden nicht verändert. Der Start oder die abschließende Prüfung ist fehlgeschlagen: Ursache beheben und bash scripts/self-host.sh start ausführen. Zurück zum bisherigen Release (Schreibzugriffe nach dem Verschieben liegen nur im Datenverzeichnis): DEPLOY.md, Abschnitt Existing installations with named volumes.\n' "$MOVE_DIRECTORY" >&2 || true
            if [[ -n "$BACKUP_ARCHIVE" ]]; then printf 'Backup: %s\n' "$BACKUP_ARCHIVE" >&2 || true; fi ;;
    esac
    return 0
}

# Order: questions that refuse and change nothing; backup; stop; copy into <data>/.move-data; verify there; put the
# copy in place (documents first, PostgreSQL last, so that start refuses until the very last step); start; check.
# Until the stop a failure leaves the installation running; from the stop on it stays stopped, and the message says so.
move_data() {
    local directory kind names pgdata='' documents='' state running everyone volume schema counts entries bytes identifier after owner_option
    command -v openssl >/dev/null || fail 'OpenSSL ist erforderlich, um den Fingerabdruck der Konfiguration zu berechnen.'
    umask 077
    lock_config
    require_data_directory
    directory=$(data_directory)
    # A comma ends the src= of a --mount option. The general rule for the path stays as it is.
    [[ "$directory" != *,* ]] ||
        fail "Abbruch: Der Pfad des Datenverzeichnisses $directory enthält ein Komma; Docker kann ihn in einer --mount-Angabe nicht verwenden.
Es wurde nichts geändert. Setzen Sie VERWALINO_DATA_DIR in der privaten Konfiguration auf einen Pfad ohne Komma und führen Sie den Befehl erneut aus."
    data_subdirectory_empty "$directory" postgres && data_subdirectory_empty "$directory" documents ||
        fail "Abbruch: Das Datenverzeichnis $directory enthält bereits Daten ($directory/postgres oder $directory/documents ist nicht leer oder nicht lesbar).
Es wurde nichts geändert. Der Befehl kopiert nur in leere Verzeichnisse, damit sich die Daten zweier Installationen nie mischen."
    for kind in pgdata documents; do
        names=$(legacy_volume_names "$kind") ||
            fail 'Docker-Volumes konnten nicht geprüft werden. Es wurde nichts geändert.'
        printf -v "$kind" '%s' "$names"
    done
    for kind in pgdata documents; do
        names="${!kind}"
        [[ "$names" != *$'\n'* ]] ||
            fail "Abbruch: Es gibt mehrere Docker-Volumes $kind des Projekts verwalino (${names//$'\n'/, }); der Befehl kann nicht wissen, welches gemeint ist.
Es wurde nichts geändert. Siehe DEPLOY.md, Abschnitt Existing installations with named volumes."
    done
    [[ -n "$pgdata" ]] || fail 'Abbruch: Es gibt kein Docker-Volume pgdata des Projekts verwalino; es gibt nichts zu verschieben.
Es wurde nichts geändert.'
    [[ -n "$documents" ]] || fail "Abbruch: Das Docker-Volume $pgdata ist vorhanden, aber das Volume documents des Projekts verwalino fehlt.
Datenbank und Dokumente werden nur gemeinsam verschoben, weil sie sonst nicht zusammenpassen. Es wurde nichts geändert. Siehe DEPLOY.md, Abschnitt Existing installations with named volumes."
    state=$(container_state db) || fail 'Docker-Container konnten nicht geprüft werden. Es wurde nichts geändert.'
    [[ -n "$state" ]] || fail 'Abbruch: Der Datenbank-Container (Dienst db) der Installation existiert nicht mehr, zum Beispiel nach docker compose down.
Es wurde nichts geändert. Starten Sie die Installation einmal mit dem Installer und der Compose-Datei des Releases, mit dem sie installiert wurde, und führen Sie den Befehl danach erneut aus. Siehe DEPLOY.md, Abschnitt Existing installations with named volumes.'
    running=$(docker ps --all --quiet --filter label=com.docker.compose.project=verwalino \
        --filter label=com.docker.compose.service=db --filter "volume=$pgdata") ||
        fail 'Docker-Container konnten nicht geprüft werden. Es wurde nichts geändert.'
    [[ -n "$running" ]] || fail "Abbruch: Der Datenbank-Container (Dienst db) nutzt das Docker-Volume $pgdata nicht.
Es wurde nichts geändert. Die Installation lief nicht auf den Volumes, die der Befehl verschieben würde. Siehe DEPLOY.md, Abschnitt Existing installations with named volumes."
    # Only the services of the installation are stopped below: a container of anyone else on a volume is refused now.
    for volume in "$pgdata" "$documents"; do
        { everyone=$(docker ps --quiet --filter "volume=$volume") &&
            running=$(docker ps --quiet --filter "volume=$volume" --filter label=com.docker.compose.project=verwalino); } ||
            fail 'Docker-Container konnten nicht geprüft werden. Es wurde nichts geändert.'
        [[ "$everyone" = "$running" ]] || fail "Abbruch: Auf dem Docker-Volume $volume läuft ein Container, der nicht zur Installation gehört.
Es wurde nichts geändert. Beenden Sie ihn und führen Sie den Befehl erneut aus; der Befehl hält nur die Dienste der Installation an."
    done

    MOVE_DIRECTORY="$directory" MOVE_PGDATA="$pgdata" MOVE_DOCUMENTS="$documents" MOVE_PHASE=checked
    # The database of the installation is dumped from its own container. Never up: that would create it again on the empty directory.
    if [[ "$state" != running\|* ]]; then
        MOVE_DB_STARTED=1
        compose start db
        database_ready || fail 'Die Datenbank wurde nicht rechtzeitig bereit.'
    fi
    # The identity of the cluster that is moved. After the start the same one must answer: a schema check alone
    # passes for a new, empty and migrated database too.
    identifier=$(doctor_sql 'SELECT system_identifier FROM pg_control_system()') && [[ "$identifier" =~ ^[0-9]+$ ]] ||
        fail 'Die Kennung der Datenbank (system_identifier) konnte nicht gelesen werden; ohne sie ließe sich nach dem Start nicht prüfen, ob die verschobene Datenbank läuft.'
    LEGACY_DOCUMENTS_VOLUME="$documents"
    backup
    LEGACY_DOCUMENTS_VOLUME=''
    # The start below uses TMP_DIR for the migration output.
    rm -rf "$TMP_DIR"
    TMP_DIR=''

    printf 'Die Installation wird angehalten.\n'
    MOVE_PHASE=stopped
    stop_writers
    compose stop db
    MOVE_DB_STARTED=0
    for volume in "$pgdata" "$documents"; do
        running=$(docker ps --quiet --filter "volume=$volume") ||
            fail 'Docker-Container konnten nicht geprüft werden.'
        [[ -z "$running" ]] || fail "Abbruch: Auf dem Docker-Volume $volume läuft nach dem Anhalten noch ein Container. Er muss vor dem Kopieren beendet werden."
    done

    prepare_data_directory
    # Only this command writes there, so what is left is its own earlier copy, never verified: not data of the installation.
    if [[ -e "$directory/.move-data" || -L "$directory/.move-data" ]]; then
        printf 'Ein früherer, abgebrochener Lauf hat ein unvollständiges Zwischenverzeichnis hinterlassen; es wird entfernt: %s\n' "$directory/.move-data"
        move_tool clean /to/.move-data
    fi
    MOVE_COPYING=1
    owner_option=$(move_tool probe /to/.move-data)
    printf 'Die Docker-Volumes werden nach %s kopiert.\n' "$directory"
    move_tool copy /from/postgres /to/.move-data/postgres /from/documents /to/.move-data/documents ${owner_option:+"$owner_option"}
    printf 'Die Kopie wird mit den Docker-Volumes verglichen.\n'
    if [[ -n "$owner_option" ]]; then
        printf '%s\n' 'Das Dateisystem des Datenverzeichnisses speichert keine Eigentümer (wie bei Docker unter macOS). Eigentümer und Gruppe werden beim Vergleich ausgelassen.'
    fi
    counts=$(move_tool verify /from/postgres /to/.move-data/postgres /from/documents /to/.move-data/documents ${owner_option:+"$owner_option"}) ||
        fail 'Die Prüfung der Kopie ist fehlgeschlagen: Volume und Datenverzeichnis unterscheiden sich.'
    for kind in postgres documents; do
        read -r entries bytes
        printf 'Geprüft: %s, %s Einträge, %s Bytes sind in Volume und Datenverzeichnis gleich.\n' "$kind" "$entries" "$bytes"
    done <<< "$counts"
    # One rename per directory, inside the container as root; the tool looks at both targets once more first.
    move_tool place /to/.move-data /to documents postgres ||
        fail 'Die geprüfte Kopie konnte nicht an ihren Platz gestellt werden.'
    MOVE_COPYING=0
    MOVE_PHASE=copied

    start_stack
    schema=$(doctor_sql 'SELECT version_num FROM alembic_version') && [[ "$schema" =~ ^[0-9]{4}$ ]] ||
        fail 'Das Schema der Datenbank konnte nach dem Start nicht gelesen werden.'
    # The start migrates to the release target: the schema may have moved on since the backup, but not back.
    [[ ! "$schema" < "$BACKUP_SCHEMA" ]] ||
        fail "Das Schema der Datenbank ($schema) ist älter als das des Backups ($BACKUP_SCHEMA)."
    after=$(doctor_sql 'SELECT system_identifier FROM pg_control_system()') && [[ "$after" =~ ^[0-9]+$ ]] ||
        fail 'Die Kennung der Datenbank (system_identifier) konnte nach dem Start nicht gelesen werden.'
    [[ "$after" = "$identifier" ]] ||
        fail "Die gestartete Datenbank ist nicht die verschobene: ihre Kennung (system_identifier) ist $after, die der verschobenen Datenbank war $identifier."
    app_health || fail 'Die Anwendung ist nach dem Start nicht bereit.'
    MOVE_PHASE=''
    printf 'Die Daten wurden in das Datenverzeichnis %s verschoben.\nBackup vor dem Verschieben: %s\n' "$directory" "$BACKUP_ARCHIVE"
    printf 'Die Docker-Volumes %s und %s bestehen unverändert weiter und werden nicht mehr benutzt. Der Installer entfernt sie nie; wann Sie sie entfernen können, steht in DEPLOY.md, Abschnitt Existing installations with named volumes.\n' "$pgdata" "$documents"
}

command="${1:-help}"
[[ "$#" = 0 ]] || shift
if [[ "$command" != doctor ]]; then
    config_filename_valid || fail 'Der Name der Konfigurationsdatei muss mit .env. beginnen, damit Git und Image-Builds die Datei auslassen.'
fi
case "$command" in
    help|--help|-h) usage; exit 0 ;;
    init) init_config "$@"; exit 0 ;;
    doctor) [[ "$#" = 0 ]] || fail 'Dieser Befehl akzeptiert keine zusätzlichen Argumente.'; doctor; exit $? ;;
    start|status|stop) [[ "$#" = 0 ]] || fail 'Dieser Befehl akzeptiert keine zusätzlichen Argumente.' ;;
    move-data) [[ "$#" = 0 ]] || fail 'Dieser Befehl akzeptiert keine zusätzlichen Argumente.' ;;
    admin|diagnose|backup|restore|update) ;;
    *) usage >&2; fail 'Unbekannter Befehl.' ;;
esac
load_config
command -v docker >/dev/null || fail 'Docker mit Compose v2 ist erforderlich.'
case "$command" in
    start)
        lock_config
        refuse_legacy_volumes
        start_stack
        ;;
    admin) admin "$@" ;;
    diagnose) diagnose "$@" ;;
    backup) backup "$@" ;;
    restore) restore "$@" ;;
    update) update "$@" ;;
    move-data) move_data ;;
    status) compose ps ;;
    stop) lock_config; stop_inbox_worker; compose stop ;;
esac
