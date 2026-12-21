package transfer

import (
	"os"
	"path/filepath"
)

// Folders a package manager, build tool or app recreates on its own. A backup
// leaves them out wherever they are: they are large, change constantly and are
// worthless to restore.
var rebuildableDirs = map[string]bool{
	"node_modules": true, "bower_components": true, ".pnpm-store": true, ".yarn": true,
	".venv": true, "__pycache__": true, ".pytest_cache": true, ".mypy_cache": true,
	".ruff_cache": true, ".tox": true, ".ipynb_checkpoints": true,
	".next": true, ".nuxt": true, ".svelte-kit": true, ".turbo": true,
	".parcel-cache": true, ".vite": true, ".angular": true, ".expo": true,
	".build": true, "DerivedData": true, ".gradle": true,
	".terraform": true, ".wrangler": true,
	".cache": true, "Caches": true,
}

// Generic names that are build output only inside a code project; elsewhere
// ("Photos/build", "Video/dist") they are the user's own folders.
var projectOutputDirs = map[string]bool{"build": true, "dist": true, "target": true, "out": true, "venv": true}

// Files that mark the folder holding them as a code project.
var projectMarkers = []string{
	"package.json", "Cargo.toml", "Package.swift", "pyproject.toml", "setup.py",
	"go.mod", "requirements.txt", "build.gradle", "build.gradle.kts", "pom.xml", "CMakeLists.txt", "Makefile",
}

// SkipBackupDir reports whether the folder at dir (named name) is rebuildable
// output that a backup should leave out.
func SkipBackupDir(dir, name string) bool {
	if rebuildableDirs[name] {
		return true
	}
	if !projectOutputDirs[name] {
		return false
	}
	parent := filepath.Dir(dir)
	for _, m := range projectMarkers {
		if _, err := os.Stat(filepath.Join(parent, m)); err == nil {
			return true
		}
	}
	return false
}
