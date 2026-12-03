"""The package version, read by the package build and by the package itself.

Each session records it in its log. Between releases, the version ends in
``.devN``, which marks unreleased code, and ``CITATION.cff`` gives the last
release. At a release, both give the released version.
"""

__version__ = "0.2.0.dev0"
