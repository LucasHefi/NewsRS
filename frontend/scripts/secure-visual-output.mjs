import { closeSync, constants, fchmodSync, fstatSync, openSync } from 'node:fs'
import { join } from 'node:path'

for (const name of ['visual-output.html', 'visual.js', 'visual.css']) {
  const path = join('visual-dist', name)
  const fd = openSync(path, constants.O_RDONLY | (constants.O_NOFOLLOW || 0))
  try {
    const info = fstatSync(fd)
    if (!info.isFile() || info.nlink !== 1) throw new Error('Neplatný soubor obrazového výstupu.')
    fchmodSync(fd, 0o644)
  } finally {
    closeSync(fd)
  }
}
