"""Build the real frontend plus a read-only demo adapter into a NEW directory.

Usage: python scripts/build_demo.py /path/to/new/site
No database, environment file, backend or test data is copied.
"""
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True)
    def ignore(directory, names):
        return {'index.html'} if Path(directory) == ROOT/'static' else set()
    shutil.copytree(ROOT/'static', output/'static', ignore=ignore)
    html = (ROOT/'static/index.html').read_text().replace('/static/', 'static/')
    marker = '<script src="static/app.js'
    assert marker in html, 'Application script location changed; update the demo builder'
    html = html.replace(marker, '<script src="demo.js" defer></script>'+marker)
    (output/'index.html').write_text(html)
    app = output/'static/app.js'
    app.write_text(app.read_text().replace('/static/', 'static/'))
    shutil.copyfile(ROOT/'demo/demo.js', output/'demo.js')
    flex = output/'static/flex/index.html'
    flex_html = flex.read_text().replace('/static/', '../').replace('href="/"', 'href="../../index.html"')
    marker = '<script src="../flex/app.js" defer></script>'
    assert marker in flex_html, 'Flex application script location changed; update the demo builder'
    flex.write_text(flex_html.replace(marker, '<script src="../flex/flex-demo.js" defer></script>'+marker))
    shutil.copyfile(ROOT/'demo/flex-demo.js', output/'static/flex/flex-demo.js')
    (output/'.nojekyll').touch()
    print(f'Static read-only demo built: {output}')


if __name__ == '__main__':
    main()
