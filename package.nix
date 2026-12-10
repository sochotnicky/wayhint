{
  lib,
  python3Packages,
  wrapGAppsHook4,
  gobject-introspection,
  at-spi2-core,
  gtk4,
  gtk4-layer-shell,
}:

let
  layerShellLib = "${gtk4-layer-shell}/lib/libgtk4-layer-shell.so";
in
python3Packages.buildPythonApplication {
  pname = "wayhint";
  version = "0.0.1";
  pyproject = true;

  src = lib.cleanSource ./.;

  build-system = [ python3Packages.setuptools ];
  dependencies = with python3Packages; [
    pygobject3
    pycairo
  ];

  nativeBuildInputs = [
    wrapGAppsHook4
    gobject-introspection
  ];
  # Typelibs (Atspi, Gtk 4, Gtk4LayerShell) end up in the wrapper's GI_TYPELIB_PATH.
  buildInputs = [
    at-spi2-core
    gtk4
    gtk4-layer-shell
  ];

  # One wrapper, not two: hand the GApps environment to the Python wrapper, and
  # preload gtk4-layer-shell there (it must load before libwayland-client), so
  # wayhint doesn't need to re-exec itself.
  # `niri` is intentionally not bundled: `niri msg` must match the running compositor.
  dontWrapGApps = true;
  preFixup = ''
    makeWrapperArgs+=(
      "''${gappsWrapperArgs[@]}"
      --prefix LD_PRELOAD : ${layerShellLib}
      --set WAYHINT_PRELOADED 1
      --set WAYHINT_LAYER_SHELL_LIB ${layerShellLib}
    )
  '';

  pythonImportsCheck = [ "wayhint" ];

  meta = {
    description = "Vimium-style keyboard hints over AT-SPI for niri/sway (Wayland)";
    mainProgram = "wayhint";
    platforms = lib.platforms.linux;
  };
}
