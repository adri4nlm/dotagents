# Advanced TypeScript Patterns

## Branded Types (Nominal Typing)
Prevents passing a generic type (e.g., `string`) where a specific domain identifier is required.

```typescript
type Brand<T, B extends string> = T & { readonly __brand: B };

type UserId = Brand<string, "UserId">;
type OrderId = Brand<string, "OrderId">;

const toUserId = (id: string): UserId => id as UserId;
const toOrderId = (id: string): OrderId => id as OrderId;

// Error: Argument of type 'UserId' is not assignable to parameter of type 'OrderId'.
function getOrder(id: OrderId) { /* ... */ }
```

## Exhaustive Switching
Ensures all cases of a discriminated union are handled at compile time.

```typescript
type RequestState = 
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success"; data: string }
  | { status: "error"; error: Error };

function handleState(state: RequestState) {
  switch (state.status) {
    case "idle": return;
    case "loading": return "Loading...";
    case "success": return state.data;
    case "error": return state.error.message;
    default: {
      const _exhaustive: never = state;
      throw new Error(`Unhandled state: ${_exhaustive}`);
    }
  }
}
```

## Advanced Utility Types

### `DeepReadonly<T>`
Recursively makes all nested properties immutable.

```typescript
type DeepReadonly<T> = {
  readonly [P in keyof T]: T[P] extends object ? DeepReadonly<T[P]> : T[P];
};
```

### `RequireExactlyOne<T>`
Enforces that exactly one property from a set is present.

```typescript
type RequireExactlyOne<T, Keys extends keyof T = keyof T> =
  Pick<T, Exclude<keyof T, Keys>> &
  {
    [K in Keys]-?: Required<Pick<T, K>> & Partial<Record<Exclude<Keys, K>, undefined>>
  }[Keys];
```

## Production-ready `tsconfig.json`
Focus on safety and modern module resolution.

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "NodeNext",
    "moduleResolution": "NodeNext",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "noImplicitOverride": true,
    "exactOptionalPropertyTypes: true",
    "declaration": true,
    "declarationMap": true,
    "incremental": true,
    "skipLibCheck": true,
    "esModuleInterop": true
  }
}
```
