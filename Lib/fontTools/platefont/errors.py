# Copyright 2026 The FontTools Authors. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Exceptions raised by the plate font builder.

Two failure layers are distinguished:

* Hard failures (:class:`PlateFontError` and subclasses) prevent the whole
  job from running, for example an invalid manifest or an output path that
  cannot be written.
* Per-source / per-glyph failures never propagate out of the build; they are
  collected into the returned report instead.
"""


class PlateFontError(Exception):
    """Base class for hard plate font build errors."""


class ManifestError(PlateFontError):
    """The usage manifest is malformed or inconsistent."""
