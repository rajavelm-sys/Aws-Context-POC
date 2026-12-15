// Example questions the user can click. They are prompts, not data: the answers always come from AWS.
export const SUGGESTED_QUESTIONS = [
  'What is the outstanding amount for each supplier?',
  'Which invoices are overdue?',
  'What are the payment terms?',
  'Which supplier has the highest outstanding amount?',
  'What is the initial release date mentioned in the available documents?',
]

// The backend refuses questions longer than this.
export const MAX_QUESTION_LENGTH = 2000
