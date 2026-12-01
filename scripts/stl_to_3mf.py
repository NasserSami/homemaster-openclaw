#!/usr/bin/env -S uv run --with trimesh --with networkx --with lxml python3
"""Convert an STL (or other trimesh-supported mesh) to 3MF.

Needed because Bambu Studio's bambustudio://open?file= protocol handler
only accepts .3mf, rejecting STL/STEP even though it imports them fine
locally (BambuStudio issue #11422, filed 2026-07-05).

Usage: stl_to_3mf.py input.stl output.3mf
"""
import sys
import trimesh

def main():
    if len(sys.argv) != 3:
        print("Usage: stl_to_3mf.py input.stl output.3mf", file=sys.stderr)
        sys.exit(1)
    mesh = trimesh.load(sys.argv[1])
    mesh.export(sys.argv[2])

if __name__ == "__main__":
    main()
