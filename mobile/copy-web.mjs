// Copies the pages from ../site into www for the app. Forecast data is left out on purpose:
// the app loads it from the live site (see App.data in site/shared.js), so it is never stale.
import { cpSync, mkdirSync, rmSync } from 'node:fs';

const FILES = ['index.html', 'radar.html', 'accuracy.html', 'privacy.html', 'shared.css', 'shared.js', 'states.json'];

rmSync('www', { recursive: true, force: true });
mkdirSync('www');
for (const file of FILES) cpSync(`../site/${file}`, `www/${file}`);
console.log(`copied ${FILES.length} files to www`);
