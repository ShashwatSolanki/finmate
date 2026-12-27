/** Human-readable password policy summary shared by registration and reset forms. */
export const PASSWORD_RULE_TEXT =
  "At least 8 characters, including an uppercase letter, a lowercase letter, a digit, and a symbol.";

const SPECIAL_CHARACTERS = "!@#$%^&*()-_=+[]{}|;:'\",.<>?/`~\\";

/** Mirrors the backend password policy so users get feedback before a 422. */
export function validatePassword(password: string): string | null {
  if (password.length < 8) return "Password must be at least 8 characters long.";
  if (password.length > 128) return "Password cannot exceed 128 characters.";
  if (!/[A-Z]/.test(password)) return "Password must contain at least one uppercase letter.";
  if (!/[a-z]/.test(password)) return "Password must contain at least one lowercase letter.";
  if (!/[0-9]/.test(password)) return "Password must contain at least one digit.";
  if (![...password].some((character) => SPECIAL_CHARACTERS.includes(character))) {
    return "Password must contain at least one special character.";
  }
  return null;
}
