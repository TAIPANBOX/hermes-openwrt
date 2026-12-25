# CI: long gates cut into parts.
#
#   @decided 2026-12-25   (paraphrased) The longest CI jobs are brought down to about 20 minutes
#                         without more jobs than needed, and no check disappears or weakens.
Feature: CI runs its long gates in parts and still runs all of them

  Scenario: One red part is a red check
    Given a CI job that runs a gate as several parts at once
    When any one of the parts fails
    Then every part is still waited for and the job fails
  # -> check_red_part_is_red

  Scenario: The runtime suite's parts are the whole suite
    Given the runtime gate cut into parts
    When the parts are put together
    Then every test and every planted fault is in them exactly once, each fault beside its own test
  # -> check_runtime_parts

  Scenario: The web interface's teeth are all planted across jobs and parts
    Given the LuCI teeth spread over CI jobs, each running parts
    When the parts of all jobs are put together
    Then every fault is gated exactly once
  # -> check_luci_parts
