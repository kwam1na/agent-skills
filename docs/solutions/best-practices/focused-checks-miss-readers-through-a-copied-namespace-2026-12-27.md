---
title: "A focused check set found by grep misses the readers that reach a change through a copy"
date: 2026-12-27
category: best-practices
module: test-suite
problem_type: best_practice
severity: medium
tags: [tests, focused-checks, fixtures, namespace, grep, integration]
applies_when: "A change adds or renames an attribute on a shared test fixture, and its checks are chosen by grepping for the fixture's name"
---

# A focused check set found by grep misses the readers that reach a change through a copy

## Problem

A delivery accepts each story on a focused set of test modules and runs the full suite
once, at integration. The story that built the installed release once per suite run
added two attributes, `build` and `shared`, to the namespace `installed_release()`
returns. Its checks were the 28 modules that name `installed_release`, and all of them
passed. At integration, three tests in a module that never names it failed with
`TypeError: 'PosixPath' object is not callable`.

## Solution

Several base classes copy the fixture onto themselves with
`for name, value in vars(installed_release()).items(): setattr(cls, name, value)`.
A class that inherits from one of them gets every attribute the namespace has, so the
new `shared` attribute hid a `shared()` method one subclass defines. The failing module
reached the fixture through that inheritance, never by name.

The fix kept the attribute readable and out of the copy: the namespace became a
`SimpleNamespace` subclass whose `shared` is a property over `_shared`, so `vars()`
no longer lists it.

When a change adds or renames an attribute on a fixture, select its checks by three
searches:

- the modules that name the fixture;
- the modules that copy it, such as `vars(...)` loops, `__dict__` updates and `setattr`
  in a loop;
- every subclass of a class that copies it, with any method or attribute the subclass
  defines that the new name could hide.

## Why This Matters

A copied namespace turns each new attribute into a class attribute of every class that
inherits the copy. A grep for the fixture finds the copier and stops there. The
subclasses that break never mention the fixture, so the focused set passes, and the
fault waits for the full suite at integration, after the story has merged.

## Prevention

Prefer handing a fixture to its readers as one attribute, such as `cls.release`, over
copying its fields onto the class. Where a copy already exists, the change that adds a
field greps the copiers' subclasses for that name before choosing its checks.

## Examples

The integration run at the merged tree found two regressions, both from stories that had
passed their focused checks. One was this shadowing. The other was three fixture
repositories left unquietened, which only the static guard over every test module
catches, and none of those stories' focused sets included that guard.

## Related

- `docs/solutions/best-practices/find-undeclared-readers-by-removing-files-2026-12-26.md`
- `docs/solutions/best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md`
