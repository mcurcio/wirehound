"""The prompts' quality checks, kept beside the prompts they grade.

- ``rubric``: what the install's Langfuse project should hold (score configs, judges, evaluation rules, the owner's
  review queue, the LLM connection the judges call through), in the API's form. Pure.
- ``reconcile``: what to do with one object, given what Langfuse holds under its name. Pure.
- ``headline_rules``: the headline prompt's rules a program can decide, checked on one answer. Pure.
- ``project``: the adapter that reads and writes the project (``evals-setup``, ``evals-check``, ``evals-queue``, and
  the traced data blocks ``digest-eval`` samples).
"""
