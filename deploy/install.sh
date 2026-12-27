#!/bin/sh
# Install My First Bank on this Linux computer, in ~/mfb:
#   curl -fsSL https://github.com/Tojaj/my-first-bank/releases/latest/download/install.sh | sh
# Options go after "sh -s --":
#   --network    phones and other devices in the home network can open the app
#   --local      only this computer can open it
#   --port N     use this port, not 8000
#   --autostart, --no-autostart    with rootless Podman: start the app after a reboot, or not
# It asks for what the options do not say. It needs Podman or Docker, with compose, and never
# overwrites an existing .env, a changed compose.yaml or a bank. A repeat finishes a broken run.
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
  while [ $# -gt 0 ]; do
    case $1 in
      --network) access=network ;;
      --local) access=local ;;
      --autostart) autostart=yes ;;
      --no-autostart) autostart=no ;;
      --port)
        [ $# -ge 2 ] || die "--port needs a number"
        [ -n "$2" ] || die "--port needs a number"
        port=$2
        shift
        ;;
      *) die "unknown option $1. The options are --network, --local, --port N, --autostart and --no-autostart." ;;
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

download() {
  curl -fsSL -o "$work/$1" "https://raw.githubusercontent.com/$REPO/v$version/deploy/$1" ||
    die "could not download $1. Check the connection, then run this again."
}

write_files() {
  umask 077
  mkdir -p "$dir"
  # Inside the directory, so that mv puts a whole file in place.
  work=$(mktemp -d "$dir/.install.XXXXXX")
  trap 'rm -rf "$work"' EXIT
  trap 'exit 1' HUP INT TERM

  download compose.yaml
  if [ -e "$dir/compose.yaml" ] || [ -L "$dir/compose.yaml" ]; then
    cmp -s "$work/compose.yaml" "$dir/compose.yaml" ||
      die "$dir/compose.yaml is not the one of version $version, so it was left alone. Move it away, then run this again."
  else
    mv "$work/compose.yaml" "$dir/compose.yaml"
  fi
  [ "$resume" = no ] || return 0

  download env.example
  cp "$work/env.example" "$work/.env"
  secret_key=$(random_hex 32)
  setup_code=$(random_hex 10)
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
    say "  1. Save a backup, if you may want the bank again. In the app: Zálohovat banku."
    say "  2. Remove the app. The bank stays:"
    say "       cd $dir && $compose down"
    say "  3. DELETE THE BANK for ever, with all children and their history:"
    say "       $engine volume rm $bank"
    say "  4. Turn off the start after a reboot, if it is on and nothing else needs it."
    say "  5. Delete the directory $dir. If you skipped step 3, keep its file .env."
    say ""
    say "Update, back up, repair: $RUNBOOK"
  } >"$work/INSTALLED.txt"
  mv "$work/INSTALLED.txt" "$file"
}

start() {
  cd "$dir"
  say "Downloading and starting the app..."
  # Standard input can be this script, which compose must not read.
  if ! $compose up -d </dev/null; then
    [ "$compose" != 'podman compose' ] ||
      say "If it could not connect to a socket, run: systemctl --user enable --now podman.socket" >&2
    die "the app did not start, see above. The files are in $dir; run this again to continue."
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
and at $RUNBOOK#if-it-does-not-start"
    sleep 2
  done
}

show_result() {
  say ""
  say "My First Bank $version is running. The app is in Czech."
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
  resume=no
  if [ -e "$dir/.env" ] || [ -L "$dir/.env" ]; then
    grep -qxF "MFB_IMAGE=$IMAGE" "$dir/.env" ||
      die "$dir/.env already belongs to another version. Nothing was changed. To update: $RUNBOOK#update"
    check_kept_settings
    resume=yes
    say "Keeping the settings in $dir/.env."
  else
    if $engine volume inspect "$VOLUME" >/dev/null 2>&1; then
      die "there already is a bank, in the volume $VOLUME, but no $dir/.env. Nothing was changed. To run that bank, install by hand: $RUNBOOK#install"
    fi
    port=${port:-8000}
    check_port
    ask_access
  fi
  ask_autostart

  say "Installing My First Bank $version in $dir, with $compose."
  write_files
  enable_autostart
  start
  write_status
  show_result
}

# The last line, so that a broken download runs nothing.
main "$@"
