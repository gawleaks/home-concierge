-- The todo list that the LLM chose for each task, and the time of day it is due.
-- Tasks from before this migration have no list; dispatch sends them to the first list.

ALTER TABLE tasks ADD COLUMN todo_entity TEXT;
ALTER TABLE tasks ADD COLUMN due_time TEXT;  -- HH:MM
