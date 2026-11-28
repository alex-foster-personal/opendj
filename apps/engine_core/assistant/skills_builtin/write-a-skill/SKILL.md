---
name: write-a-skill
description: Use when the DJ asks OJ to learn a job, or OJ drafts a skill to offer or save
---
A skill is a job of three or more steps you do the same way each time. A taste or a single fact is a note for `memory_add`, not a skill.

1. Read the skills index. If a skill already does part of the job, link it with its name in double square brackets, as [[build-a-set]] links [[play-a-set-and-watch-it]], and do not copy its steps.
2. Name it in kebab-case, a verb first, 40 characters or fewer.
3. Write one description line that starts with "Use when" and says when to follow it.
4. Write the steps as a numbered list, one action each, naming each tool exactly in backticks.
5. Keep it to 30 lines or fewer.
6. Offer it with `skill_offer`. Call `skill_save` yourself only when he asked in words to save or learn it.
7. Say in one line what you saved and that Undo takes it back.
