# Bible lib

The framework's shared Python Bible abstraction and scripture.api.bible client:
book identifiers, verse queries, formatting and cached API requests live here.
The Django website uses it from `walkasjesus_app`; website-specific local Bible
adapters live in `walkasjesus_app/models/bibles.py`. The separate
`data/lawofmessiah` submodule contains its own copy for its processing scripts.
Keep generic Bible/API behavior here and site-specific integration in the site.
Preserve cache behavior, verse numbering and source attribution; verify license
and usage restrictions before adding sources. Tests live in `bible_lib/tests/`
inside the Python package.

## Features

The bible lib can be used query bible texts in a variety of languages.

* Get a list of supported bibles using scripture.api.bible
* Caching of bible.api responses to reduce web traffic
* Get a single or multiple bible verses given a book, chapter and verse.

## Usage

Before being able to connect to the scripture.api.bible API, 
you need to register and request an API key.
Pass the API key to `BibleFactory`. The website supplies it from its settings;
do not commit keys or expose them in examples or logs.

Once configured, you can use it like this:

``` python
import os

from bible_lib import BibleFactory
from bible_lib import BibleBooks

# The dictionary maps Bible IDs to Bible objects.
factory = BibleFactory(os.environ['BIBLE_API_KEY'])
supported_bibles = factory.all()

bible = factory.create('ead7b4cc5007389c-01')

text = bible.verse(BibleBooks.John, 3, 16)
```
