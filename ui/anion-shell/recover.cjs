const fs = require('fs');
const prettier = require('prettier');

async function run() {
  const css = fs.readFileSync('dist/assets/index-DtLFTwZs.css', 'utf-8');
  
  const idx1 = css.indexOf('.aria-settings__range::-webkit-slider-runnable-track');
  let idx2 = css.indexOf('@keyframes fade-in');
  
  if (idx1 !== -1 && idx2 !== -1) {
    const missingCss = css.substring(idx1, idx2);
    const formatted = await prettier.format(missingCss, { parser: 'css' });
    fs.appendFileSync('src/styles/components.css', '\n' + formatted);
    console.log("Recovered " + formatted.length + " bytes of formatted CSS!");
  } else {
    console.log("Could not find indices", idx1, idx2);
  }
}

run();
