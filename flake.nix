{
  description = "wayhint: Vimium-style keyboard hints over AT-SPI for niri/sway (Wayland)";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
    in
    {
      packages = forAll (pkgs: rec {
        wayhint = pkgs.callPackage ./package.nix { };
        default = wayhint;
      });

      overlays.default = final: prev: {
        wayhint = final.callPackage ./package.nix { };
      };

      devShells = forAll (pkgs:
        let
          python = pkgs.python3.withPackages (ps: [ ps.pygobject3 ps.pycairo ]);
          giLibs = with pkgs; [
            at-spi2-core gtk4 gtk4-layer-shell glib gobject-introspection
            pango gdk-pixbuf harfbuzz graphene
          ];
        in
        {
          default = pkgs.mkShell {
            packages = [ python ];
            nativeBuildInputs = [ pkgs.gobject-introspection ];
            buildInputs = giLibs;
            GI_TYPELIB_PATH = pkgs.lib.makeSearchPath "lib/girepository-1.0" giLibs;
            # ctypes.util.find_library doesn't work on NixOS; point at the lib directly.
            WAYHINT_LAYER_SHELL_LIB = "${pkgs.gtk4-layer-shell}/lib/libgtk4-layer-shell.so";
          };
        });
    };
}
