---
name: typescript-pro
description: Advanced TypeScript development patterns, type-safe API design, and build optimization. Use when building complex TypeScript applications that require high type safety, branded types, or custom utility types.
---

# TypeScript Pro

Advanced workflows and coding standards for type-safe software development.

## Core Development Workflow

1. **Architecture Analysis**: Review `tsconfig.json`, evaluate type coverage, and project references.
2. **Type-First Design**: Define data shapes and APIs using branded types, generics, and utility types BEFORE implementation.
3. **Type-Safe Implementation**: Leverage discriminated unions, type guards, and conditional types.
4. **Verification**: Continuously run `tsc --noEmit` and use `type-coverage` to maintain standards.

## Mandatory Practices

- **Branded Types**: Use nominal typing for domain identifiers (e.g., `UserId`, `OrderId`) to prevent type mix-ups.
- **Discriminated Unions**: Model states and complex data using discriminated unions for exhaustive type checking.
- **`satisfies` Operator**: Validate objects match a type while retaining specific literal types.
- **Type Predicates**: Implement custom type guards using `value is Type`.
- **Import Discipline**: Use `import type` where applicable; avoid mixing type-only and value imports in the same statement.

## Prohibited Practices

- **Explicit `any`**: Prohibited unless documented with a strong justification.
- **Enums**: Prefer `const` objects with `as const` for better runtime behavior and type safety.
- **Assertion Caution**: Avoid `as` type assertions; prefer type narrowing via guards.
- **Disabling Strictness**: Never disable `strict: true` or specific strictness flags like `strictNullChecks`.

## Advanced Patterns & References

See [references/advanced-patterns.md](references/advanced-patterns.md) for:
- Branded Type implementation
- Exhaustive Switching patterns
- Advanced Utility Types (`DeepReadonly`, `RequireExactlyOne`)
- Production-ready `tsconfig.json` boilerplate
