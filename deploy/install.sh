#!/bin/sh
# Install My First Bank on this Linux computer, in ~/mfb, or update it there:
#   curl -fsSL https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh | sh
# Options go after "sh -s --":
#   --network    phones and other devices in the home network can open the app
#   --local      only this computer can open it
#   --port N     use this port, not 8000
#   --autostart, --no-autostart    with rootless Podman: start the app after a reboot, or not
#   --update     update an older version without asking
# It asks for what the options do not say. It needs Podman or Docker, with compose, and never
# overwrites your settings, a changed compose.yaml or a bank. A repeat finishes a broken run.
set -eu

# tools/release.py fills this in when it attaches the script to a release.
IMAGE=

REPO=Tojaj/my-first-bank
VOLUME=mfb-data
RUNBOOK=https://github.com/$REPO/blob/main/docs/runbook.md

say() { printf '%s\n' "$*"; }
warn() { printf 'Warning: %s\n' "$*" >&2; }
die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}
have() { command -v "$1" >/dev/null 2>&1; }

read_options() {
  access=''
  port=''
  autostart=ask
  agreed=no
  while [ $# -gt 0 ]; do
    case $1 in
      --network) access=network ;;
      --local) access=local ;;
      --autostart) autostart=yes ;;
      --no-autostart) autostart=no ;;
      --update) agreed=yes ;;
      --port)
        [ $# -ge 2 ] || die "--port needs a number"
        [ -n "$2" ] || die "--port needs a number"
        port=$2
        shift
        ;;
      *) die "unknown option $1. The options are --network, --local, --port N, --autostart, --no-autostart and --update." ;;
    esac
    shift
  done
  case $port in
    '') return 0 ;;
    0* | *[!0-9]* | ??????*) die "$port is not a port" ;;
  esac
  [ "$port" -le 65535 ] || die "$port is not a port"
}

check_system() {
  [ "$(uname -s)" = Linux ] || die "this script works only on Linux"
  case $(uname -m) in
    x86_64 | aarch64 | arm64) ;;
    *) die "the app needs a 64-bit x86 or ARM processor and system" ;;
  esac
  # A Raspberry Pi can run a 64-bit kernel under a 32-bit system.
  if have getconf && [ "$(getconf LONG_BIT)" = 32 ]; then
    die "this system is 32-bit. Install a 64-bit one, such as Raspberry Pi OS (64-bit)."
  fi
  have curl || die "curl is missing. Install the package curl."
  if have timedatectl && [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = no ]; then
    warn "the clock is not synchronized, and interest depends on it. Try: sudo timedatectl set-ntp true"
  fi
}

# Sets engine and compose. Podman is preferred.
find_engine() {
  problem='Podman or Docker is missing. Install one of them, with compose.'
  if have podman; then
    engine=podman
    if ! podman info >/dev/null 2>&1; then
      problem='Podman does not work. See what this says: podman info'
    elif podman compose version >/dev/null 2>&1; then
      compose='podman compose'
      return
    elif have podman-compose; then
      compose=podman-compose
      return
    else
      problem='Podman has no compose. Install the package podman-compose.'
    fi
  fi
  if have docker; then
    engine=docker
    if ! docker info >/dev/null 2>&1; then
      have podman ||
        problem='Docker does not work. Is it running, and may you use it? See what this says: docker info'
    elif docker compose version >/dev/null 2>&1; then
      compose='docker compose'
      return
    else
      have podman || problem='Docker has no compose. Install its compose plugin.'
    fi
  fi
  die "$problem"
}

check_port() {
  result=0
  curl -s --noproxy '*' --max-time 3 -o /dev/null "http://127.0.0.1:$port/" || result=$?
  # 7: nothing listens there.
  [ "$result" = 7 ] ||
    die "another program uses the port $port. Choose another one, such as --port 8080."
}

# Standard input can be this script itself, so questions go to the terminal.
has_terminal() { (: </dev/tty) 2>/dev/null; }

ask_access() {
  [ -z "$access" ] || return 0
  has_terminal || die "there is no terminal to ask in. Add --network or --local."
  {
    say "Who can open the app?"
    say "  1) every phone and computer in your home network"
    say "  2) only this computer"
  } >/dev/tty
  while [ -z "$access" ]; do
    printf 'Choose 1 or 2 [1]: ' >/dev/tty
    read -r answer </dev/tty || die "no answer, nothing was installed"
    case $answer in
      '' | 1) access=network ;;
      2) access=local ;;
    esac
  done
}

# The IPv4 addresses of this computer, the one of its default route first. Those of virtual
# networks of containers and machines are left out.
addresses() {
  have ip || return 0
  main_address=$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  ip -4 -o addr show scope global 2>/dev/null |
    awk -v first="$main_address" '
      $2 ~ /^(docker|podman|cni|br-|veth|virbr|lxc)/ { next }
      { sub("/.*", "", $4); if ($4 == first) found = 1; else rest = rest $4 "\n" }
      END { if (found) print first; printf "%s", rest }'
}

# What people can type in a browser on another device, separated by commas.
host_names() {
  name=$(uname -n | tr '[:upper:]' '[:lower:]')
  {
    addresses
    case $name in
      '' | localhost | localhost.* | *[!a-z0-9.-]*) ;;
      *.*) say "$name" ;;
      *)
        say "$name"
        say "$name.local"
        ;;
    esac
  } | paste -s -d , -
}

time_zone() {
  zone=''
  if have timedatectl; then
    zone=$(timedatectl show -p Timezone --value 2>/dev/null) || zone=''
  fi
  [ -n "$zone" ] || zone=$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*/zoneinfo/||p')
  case $zone in
    # UTC means that nobody set the zone: the default of env.example is a better guess.
    *[!A-Za-z0-9/_+-]* | Etc/*) ;;
    */*) say "$zone" ;;
  esac
}

random_hex() {
  value=$(od -An -v -N "$1" -tx1 /dev/urandom | tr -d ' \n')
  [ ${#value} -eq $(($1 * 2)) ] || die "/dev/urandom gave no random value"
  say "$value"
}

# 8 letters and digits, easy to type on a phone: no 0, o, 1, i or l. 31^8 codes are enough for
# the minutes before the first account exists.
random_code() {
  value=$(LC_ALL=C tr -dc 'a-hjkmnp-z2-9' </dev/urandom 2>/dev/null | head -c 8)
  [ ${#value} -eq 8 ] || die "/dev/urandom gave no random value"
  say "$(printf '%s' "$value" | sed 's/^..../&-/')"
}

# Sets a variable in the new .env. The line must exist, so that a renamed one is noticed.
set_variable() {
  grep -q "^$1=" "$work/.env" || die "env.example of this version has no $1"
  sed "s|^$1=.*|$1=$2|" "$work/.env" >"$work/.env.next"
  mv "$work/.env.next" "$work/.env"
}

variable() { sed -n "s/^$1=//p" "$dir/.env" | tail -n 1; }

# A repeat keeps .env, so an option that asks for something else must not pass in silence.
check_kept_settings() {
  kept=network
  case $(variable MFB_BIND) in
    '' | 127.0.0.1) kept=local ;;
  esac
  kept_port=$(variable MFB_PORT)
  change=''
  if [ -n "$access" ] && [ "$access" != "$kept" ]; then
    if [ "$access" = local ]; then
      change=' MFB_BIND=127.0.0.1'
    else
      change=' MFB_BIND=0.0.0.0 and MFB_ALLOWED_HOSTS with the addresses of this computer'
    fi
  fi
  if [ -n "$port" ] && [ "$port" != "${kept_port:-8000}" ]; then
    change="$change${change:+ and} MFB_PORT=$port"
  fi
  [ -z "$change" ] ||
    die "$dir/.env is kept, and it says something else than your options. Nothing was changed. Set$change in that file, then run this again without options."
}

# download VERSION FILE [NAME]: a file of deploy/ of that version.
download() {
  curl -fsSL -o "$work/${3:-$2}" "https://raw.githubusercontent.com/$REPO/v$1/deploy/$2" ||
    die "could not download $2. Check the connection, then run this again."
}

make_work_directory() {
  umask 077
  mkdir -p "$dir"
  # A run that was killed could not remove its own, and it can hold a copy of the settings.
  rm -rf "$dir"/.install.*
  # Inside the directory, so that mv puts a whole file in place.
  work=$(mktemp -d "$dir/.install.XXXXXX")
  trap 'rm -rf "$work"' EXIT
  trap 'exit 1' HUP INT TERM
}

write_files() {
  make_work_directory
  download "$version" compose.yaml
  if [ -e "$dir/compose.yaml" ] || [ -L "$dir/compose.yaml" ]; then
    cmp -s "$work/compose.yaml" "$dir/compose.yaml" ||
      die "$dir/compose.yaml is not the one of version $version, so it was left alone. Move it away, then run this again."
  else
    mv "$work/compose.yaml" "$dir/compose.yaml"
  fi
  [ "$mode" = install ] || return 0

  download "$version" env.example
  cp "$work/env.example" "$work/.env"
  secret_key=$(random_hex 32)
  setup_code=$(random_code)
  set_variable MFB_IMAGE "$IMAGE"
  set_variable MFB_SECRET_KEY "$secret_key"
  set_variable MFB_SETUP_CODE "$setup_code"
  if [ "$access" = network ]; then
    set_variable MFB_BIND 0.0.0.0
    set_variable MFB_ALLOWED_HOSTS "$(host_names)"
  else
    set_variable MFB_BIND 127.0.0.1
  fi
  zone=$(time_zone)
  [ -z "$zone" ] || set_variable TZ "$zone"
  if [ "$port" != 8000 ]; then
    printf '\n# The port of this computer on which the app listens.\nMFB_PORT=%s\n' "$port" >>"$work/.env"
  fi
  mv "$work/.env" "$dir/.env"
}

# Sets old_version from the settings. Stops unless this script holds a higher version.
check_old_version() {
  [ ! -L "$dir/.env" ] || die "$dir/.env is a link, so it is not updated. To update by hand: $RUNBOOK#update"
  old_image=$(variable MFB_IMAGE)
  old_version=$(printf '%s\n' "$old_image" |
    sed -n "s|^${IMAGE%%:*}:\\([0-9]*\\.[0-9]*\\.[0-9]*\\)@sha256:[0-9a-f]*\$|\\1|p")
  [ -n "$old_version" ] ||
    die "$dir/.env does not name a released version, but MFB_IMAGE=$old_image. Nothing was changed. To update by hand: $RUNBOOK#update"
  order=$(printf '%s.%s\n' "$old_version" "$version" | awk -F. '{
    for (i = 1; i <= 3; i++) if ($i + 0 != $(i + 3) + 0) { print ($i + 0 < $(i + 3) + 0 ? "older" : "newer"); exit }
    print "same" }')
  case $order in
    newer) die "version $old_version is installed, and this script is for the older $version. Nothing was changed. To go back: $RUNBOOK#go-back-to-the-previous-version" ;;
    same) die "$dir/.env names another image of the same version $version. Nothing was changed." ;;
  esac
  bank=$(variable MFB_VOLUME)
  bank=${bank:-$VOLUME}
  $engine volume inspect "$bank" >/dev/null 2>&1 ||
    die "$engine has no volume $bank, so there is no bank to update. Nothing was changed. If the app never started, move $dir away and run this again."
}

ask_update() {
  notes=https://github.com/$REPO/releases
  by_hand=no
  if [ "${old_version%%.*}" != "${version%%.*}" ]; then
    by_hand=yes
    has_terminal ||
      die "version $version needs a step by hand, so update in a terminal. Read first: $notes"
  elif [ "$agreed" = yes ]; then
    return 0
  fi
  has_terminal || die "version $old_version is installed. To update it to $version, add --update."
  {
    say "Version $old_version is installed. This updates it to $version."
    say "What changed: $notes"
    say "The bank and your settings stay, and the database is copied first."
    if [ "$by_hand" = yes ]; then
      say ""
      say "THIS UPDATE NEEDS A STEP BY HAND. The text of the release says which one."
    fi
  } >/dev/tty
  while :; do
    if [ "$by_hand" = yes ]; then
      printf 'Did you read it and do what it says? [y/N]: ' >/dev/tty
    else
      printf 'Update now? [Y/n]: ' >/dev/tty
    fi
    read -r answer </dev/tty || die "no answer, nothing was changed"
    case $answer in
      [Yy] | [Yy][Ee][Ss]) return 0 ;;
      '') [ "$by_hand" = yes ] || return 0 ;;
      [Nn] | [Nn][Oo]) ;;
      *) continue ;;
    esac
    say "Nothing was changed."
    exit 0
  done
}

# The new .env: yours, with the new image and the variables that it does not have yet, each with
# the comment and the default of env.example. A renamed variable, or one that changes its
# meaning, needs a step of its own here, which depends on $old_version.
new_settings() {
  sed "s|^MFB_IMAGE=.*|MFB_IMAGE=$IMAGE|" "$dir/.env" >"$work/.env"
  # The first file gives the names that exist; the second one is read by paragraphs.
  awk -v version="$version" '
    FNR == 1 { file++ }
    file == 1 { if (match($0, /^[A-Z_]+=/)) known[substr($0, 1, RLENGTH)] = 1; next }
    /^$/ { text = ""; next }
    { text = text $0 "\n" }
    match($0, /^[A-Z_]+=/) {
      if (!(substr($0, 1, RLENGTH) in known)) {
        if (text ~ /^# Required/ && RLENGTH == length($0)) print substr($0, 1, RLENGTH - 1) >missing
        if (!added++) printf "\n# New in version %s:\n", version
        else printf "\n"
        printf "%s", text
      }
      text = ""
    }' missing="$work/missing" "$work/.env" "$work/env.example" >"$work/added"
  if [ -s "$work/missing" ]; then
    die "version $version needs settings that have no default. Nothing was changed. Add to $dir/.env, then run this again: $(paste -s -d ' ' "$work/missing"). They are explained in https://github.com/$REPO/blob/v$version/deploy/env.example"
  fi
  if [ -s "$work/added" ]; then
    say "New settings in .env:"
    sed -n 's/^\([A-Z_]*=.*\)/  \1/p' "$work/added"
    cat "$work/added" >>"$work/.env"
  fi
}

copy_database() {
  say "Copying the database..."
  # The second command is for an app that does not run. It does not use compose, because
  # podman-compose 1.3.0 prints the ID of a pod before the output of the container.
  $compose exec -T web /srv/backup.sh </dev/null >"$work/copy" 2>/dev/null ||
    $engine run --rm --network none -v "$bank:/data" --entrypoint /srv/backup.sh "$old_image" \
      </dev/null >"$work/copy" ||
    die "the database could not be copied, so nothing was updated"
  # Every SQLite file starts with these characters.
  [ "$(head -c 15 "$work/copy")" = 'SQLite format 3' ] ||
    die "the copy of the database is damaged, so nothing was updated"
  mv "$work/copy" "$dir/before-update.sqlite3"
}

# Everything that can fail comes before the app stops. The last file to change is .env: until
# then a repeat does the whole update again, and after it a repeat only starts the app.
update() {
  make_work_directory
  cd "$dir"
  download "$old_version" compose.yaml original.yaml
  download "$version" compose.yaml
  download "$version" env.example
  # An update that broke off has put the new file there already.
  if ! cmp -s compose.yaml "$work/original.yaml" && ! cmp -s compose.yaml "$work/compose.yaml"; then
    diff "$work/original.yaml" compose.yaml >&2 || :
    die "$dir/compose.yaml was changed by hand, see above, and an update replaces it. Nothing was changed. Undo that, or update by hand: $RUNBOOK#update"
  fi
  new_settings
  say "Downloading version $version..."
  $engine pull "$IMAGE" </dev/null || die "could not download the image. Nothing was changed; run this again."
  copy_database

  mv "$work/original.yaml" compose.yaml.old
  cp .env "$work/.env.old"
  mv "$work/.env.old" .env.old
  say "Stopping the old version..."
  $compose down </dev/null || die "the old version could not be stopped. Run this again."
  say "The old version is stopped."
  mv "$work/compose.yaml" compose.yaml
  mv "$work/.env" .env
}

has_linger() { [ "$(loginctl show-user "$user" -p Linger --value 2>/dev/null)" = yes ]; }
has_restart() { systemctl --user is-enabled podman-restart.service >/dev/null 2>&1; }

# Rootless Podman needs two settings of the user to start the app after a reboot.
# Sets autostart: "engine" (Docker, nothing to do), "none" (no systemd), "root",
# "yes" or "no".
ask_autostart() {
  user=$(id -un)
  if [ "$engine" = docker ]; then
    autostart=engine
    return
  elif ! have systemctl || ! have loginctl; then
    [ "$autostart" != yes ] || warn "this system has no systemd, so --autostart does nothing"
    autostart=none
    return
  elif [ "$(id -u)" = 0 ]; then
    autostart=root
    return
  elif has_linger && has_restart; then
    autostart=yes
    return
  fi
  [ "$autostart" = ask ] || return 0
  if ! has_terminal; then
    autostart=no
    return
  fi
  {
    say ""
    say "Start the app again after a reboot? Podman does not do that by itself. It needs:"
    say "  - 'restart: always' on the container, which this app has"
    say "  - systemctl --user enable podman-restart.service"
    say "    starts all your containers that have 'restart: always', not only this one"
    say "  - loginctl enable-linger $user"
    say "    lets your services and containers run while you are not logged in"
    say "Without the last one, the app can also stop when you log out."
  } >/dev/tty
  while [ "$autostart" = ask ]; do
    printf 'Enable both now? [Y/n]: ' >/dev/tty
    read -r answer </dev/tty || die "no answer, nothing was changed"
    case $answer in
      '' | [Yy] | [Yy][Ee][Ss]) autostart=yes ;;
      [Nn] | [Nn][Oo]) autostart=no ;;
    esac
  done
}

# Failures are only reported, by show_autostart at the end: the app works without this.
enable_autostart() {
  [ "$autostart" = yes ] || return 0
  has_restart || systemctl --user enable podman-restart.service </dev/null || :
  # Most systems allow this without sudo. Do not wait for a password here.
  has_linger || loginctl --no-ask-password enable-linger "$user" </dev/null || :
}

# What is on now, and the commands for what is missing.
show_autostart() {
  case $autostart in
    engine)
      say "Start after a reboot: yes, if the Docker service starts at boot."
      return
      ;;
    none)
      say "Start after a reboot: NO. This system has no systemd, so start the app yourself."
      return
      ;;
    root)
      if systemctl is-enabled podman-restart.service >/dev/null 2>&1; then
        say "Start after a reboot: yes."
      else
        say "Start after a reboot: NO, the app will not start by itself. To change that, run:"
        say "  systemctl enable podman-restart.service"
      fi
      return
      ;;
  esac
  if has_restart && has_linger; then
    say "Start after a reboot: yes."
    return
  fi
  say "Start after a reboot: NO, the app will not start by itself. To change that, run:"
  has_restart || say "  systemctl --user enable podman-restart.service"
  has_linger || {
    if [ "$autostart" = yes ]; then
      # It was just refused without sudo.
      say "  sudo loginctl enable-linger $user"
    else
      say "  loginctl enable-linger $user   (with sudo, if it is refused)"
    fi
    say "Until the last command is run, the app can also stop when you log out."
  }
}

title='My First Bank: about this installation'

# Tells whoever opens the directory later what is here. It holds no secret.
write_status() {
  file=$dir/INSTALLED.txt
  status=yes
  bank=$(variable MFB_VOLUME)
  bank=${bank:-$VOLUME}
  if [ -e "$file" ] || [ -L "$file" ]; then
    if ! head -n 1 "$file" 2>/dev/null | grep -qxF "$title"; then
      status=no
      warn "$file is not from this script, so it was left alone"
      return 0
    fi
  fi
  {
    say "$title"
    say "Written by install.sh, which replaces this file when it runs again."
    say ""
    say "Installed: version $version on $(date +%Y-%m-%d), with $compose"
    say "The version that runs now is in the line MFB_IMAGE of .env."
    show_autostart
    say ""
    say "Files in $dir:"
    say "  .env           your settings and the secret key; do not share it"
    say "  compose.yaml   how the container runs; an update replaces it"
    say "The bank itself is in the volume $bank of $engine, not in this directory."
    say ""
    say "Stop and start:"
    say "  cd $dir"
    say "  $compose down"
    say "  $compose up -d"
    case $autostart in
      engine | none) ;;
      root)
        say ""
        say "Turn off the start after a reboot, for all containers of root:"
        say "  systemctl disable podman-restart.service"
        ;;
      *)
        say ""
        say "Turn off the start after a reboot. Both concern all your containers and services, so"
        say "skip what something else needs. Without linger, the app can stop when you log out:"
        say "  systemctl --user disable podman-restart.service"
        say "  loginctl disable-linger $user"
        ;;
    esac
    say ""
    say "Uninstall:"
    say "  1. Save a backup, if you may want the bank again. In the app: Back up the bank (Zálohovat banku)."
    say "  2. Remove the app. The bank stays:"
    say "       cd $dir && $compose down"
    say "  3. DELETE THE BANK for ever, with all children and their history:"
    say "       $engine volume rm $bank"
    say "  4. Turn off the start after a reboot, if it is on and nothing else needs it."
    say "  5. Delete the directory $dir. If you skipped step 3, keep its file .env."
    say ""
    say "Update to the newest version:"
    say "  curl -fsSL https://github.com/$REPO/releases/latest/download/install.sh | sh"
    if [ -e "$dir/before-update.sqlite3" ]; then
      say ""
      say "before-update.sqlite3 is the whole bank from before the last update. Deleting the bank"
      say "in the app does not delete this file."
    fi
    say ""
    say "Back up, go back, repair: $RUNBOOK"
  } >"$work/INSTALLED.txt"
  mv "$work/INSTALLED.txt" "$file"
}

start() {
  cd "$dir"
  say "Starting the app..."
  go_back=''
  [ ! -e .env.old ] || go_back="
To go back to the version before the update: $RUNBOOK#go-back-to-the-previous-version"
  # Standard input can be this script, which compose must not read.
  if ! $compose up -d </dev/null; then
    [ "$compose" != 'podman compose' ] ||
      say "If it could not connect to a socket, run: systemctl --user enable --now podman.socket" >&2
    die "the app did not start, see above. The files are in $dir; run this again to continue.$go_back"
  fi
  port=$(variable MFB_PORT)
  port=${port:-8000}
  bind=$(variable MFB_BIND)
  case $bind in
    '' | 0.0.0.0) address=127.0.0.1 ;;
    *) address=$bind ;;
  esac
  tries=0
  until [ "$(curl -s --noproxy '*' --max-time 3 -H 'Host: localhost' "http://$address:$port/healthz")" = ok ]; do
    tries=$((tries + 1))
    [ "$tries" -lt 60 ] || die "the app does not answer. Look at its log:
  cd $dir && $compose logs web
and at $RUNBOOK#if-it-does-not-start$go_back"
    sleep 2
  done
}

show_next_steps() {
  code=$(variable MFB_SETUP_CODE)
  [ -z "$code" ] || say "Setup code:         $code   (for the first parent account)"
  say ""
  say "Left to do:"
  say "- Open the app and create the first parent account."
  case $bind in
    127.0.0.1 | '') ;;
    *)
      say "- Give this computer a fixed address in your router. Another name or address must be"
      say "  in MFB_ALLOWED_HOSTS in $dir/.env. Never open the app to the internet."
      ;;
  esac
  say "- Copy the bank to another machine regularly:"
  say "  $RUNBOOK#back-up"
}

show_result() {
  say ""
  say "My First Bank $version is running. The app is in English and Czech."
  say ""
  if [ "$address" = 127.0.0.1 ]; then
    say "On this computer:   http://localhost:$port"
  fi
  case $bind in
    127.0.0.1 | '') ;;
    0.0.0.0)
      lan=$(addresses | head -n 1)
      if [ -n "$lan" ]; then
        say "On other devices:   http://$lan:$port"
      else
        warn "found no address of this computer. Add it to MFB_ALLOWED_HOSTS in $dir/.env."
      fi
      ;;
    *) say "On other devices:   http://$bind:$port" ;;
  esac
  if [ "$mode" = update ]; then
    say "Before the update:  $dir/before-update.sqlite3, a copy of the whole bank"
  else
    show_next_steps
  fi
  say ""
  show_autostart
  [ "$status" = no ] ||
    say "How to turn this off, stop or uninstall the app: $dir/INSTALLED.txt"
}

main() {
  # On Debian, a normal user does not have the directory of ip.
  PATH=$PATH:/usr/sbin:/sbin
  # Compose would prefer these to the values in .env.
  unset MFB_IMAGE MFB_ENV_FILE MFB_BIND MFB_PORT MFB_VOLUME COMPOSE_FILE COMPOSE_PROJECT_NAME

  read_options "$@"
  [ -n "$IMAGE" ] ||
    die "this is the script without a version. Take the one from https://github.com/$REPO/releases/latest"
  version=${IMAGE#*:}
  version=${version%%@*}
  dir=$HOME/mfb

  check_system
  find_engine
  mode=install
  if [ -e "$dir/.env" ] || [ -L "$dir/.env" ]; then
    mode=resume
    grep -qxF "MFB_IMAGE=$IMAGE" "$dir/.env" || mode=update
  fi
  case $mode in
    install)
      if $engine volume inspect "$VOLUME" >/dev/null 2>&1; then
        die "there already is a bank, in the volume $VOLUME, but no $dir/.env. Nothing was changed. To run that bank, install by hand: $RUNBOOK#install"
      fi
      port=${port:-8000}
      check_port
      ask_access
      ;;
    resume)
      check_kept_settings
      say "Keeping the settings in $dir/.env."
      ;;
    update)
      check_old_version
      check_kept_settings
      ask_update
      # Whoever declined this at the installation is not asked at every update.
      [ "$autostart" != ask ] || autostart=no
      ;;
  esac
  ask_autostart

  if [ "$mode" = update ]; then
    say "Updating My First Bank in $dir from $old_version to $version, with $compose."
    update
  else
    say "Installing My First Bank $version in $dir, with $compose."
    write_files
  fi
  enable_autostart
  start
  write_status
  show_result
}

# The last line, so that a broken download runs nothing.
main "$@"
