{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  packages = [ pkgs.uv pkgs.ffmpeg pkgs.tesseract ];
  # /run/opengl-driver/lib carries libcuda for CUDA-enabled PyTorch wheels on NixOS.
  env.LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.zlib pkgs.stdenv.cc.cc.lib ] + ":/run/opengl-driver/lib";
}
