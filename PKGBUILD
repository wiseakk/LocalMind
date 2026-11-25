# Local build from a LocalMind source checkout on CachyOS / Arch.
pkgname=localmind
pkgver=1.0.0rc3
pkgrel=7
pkgdesc='Local, offline-capable desktop AI assistant'
arch=('x86_64')
url='https://github.com/wiseakk/LocalMind'
license=('MIT' 'Apache-2.0' 'OFL-1.1')
depends=('python>=3.14' 'python<3.15' 'python-fastapi' 'uvicorn' 'python-httpx' 'python-dotenv'
         'python-python-multipart' 'python-pypdf' 'python-pillow' 'python-psutil'
         'python-nvidia-ml-py' 'pyside6' 'qt6-webengine' 'qt6-wayland' 'python-pip' 'ollama')
optdepends=('ollama-cuda: NVIDIA acceleration for Ollama'
            'pipewire-pulse: microphone and playback through Qt WebEngine'
            'wireplumber: PipeWire session manager'
            'libsecret: Home Assistant token storage through Secret Service'
            'hyprland: supported Wayland window controls')
options=('!strip' '!debug')

package() {
    local target="$pkgdir/usr/lib/localmind"
    install -d "$target"
    cp -r "$startdir/config" "$startdir/static" "$target/"
    local revision="${LOCALMIND_SOURCE_REVISION:-unrecorded}"
    [[ "$revision" == unrecorded || "$revision" =~ ^[0-9a-f]{40}$ ]] || return 1
    install -d "$pkgdir/usr/share/doc/localmind"
    printf 'version=%s-%s\nsource_revision=%s\n' "$pkgver" "$pkgrel" "$revision" \
        > "$pkgdir/usr/share/doc/localmind/build-info"
    install -Dm644 "$startdir/LICENSE" "$pkgdir/usr/share/licenses/localmind/LICENSE"
    install -Dm644 "$startdir/start.py" "$target/start.py"
    install -Dm644 "$startdir/installer/linux/voice-cpu-wheels.lock" "$target/voice-cpu-wheels.lock"
    install -m644 "$startdir/requirements.txt" "$startdir/requirements-voice.txt" "$target/"
    for source_file in "$startdir"/localmind/*.py; do
        install -Dm644 "$source_file" "$target/localmind/${source_file##*/}"
    done
    install -Dm755 "$startdir/installer/linux/localmind" "$pkgdir/usr/bin/localmind"
    install -Dm644 "$startdir/installer/linux/localmind.desktop" \
        "$pkgdir/usr/share/applications/localmind.desktop"
    install -Dm644 "$startdir/static/assets/localmind.png" \
        "$pkgdir/usr/share/icons/hicolor/256x256/apps/localmind.png"
}
