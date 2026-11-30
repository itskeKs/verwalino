Feature: Sign-out ends the session
  Signing out ends that session on the server, not only in the browser: a copy of the
  session that someone made earlier is refused afterwards. The user's other sessions
  stay signed in.

  Scenario: A copy of the session is refused after the user signs out
    Given a user who is signed in
    And a copy of the user's session was made
    When the user signs out
    Then the copy of the session is refused

  Scenario: Signing out leaves the user's other session signed in
    Given a user who is signed in
    And the user is also signed in on a second device
    When the user signs out on the first device
    Then the first device is no longer signed in
    And the second device is still signed in
