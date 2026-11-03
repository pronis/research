# react-dev

Type-safe React = compile-time guarantees = confident refactoring.

Use for typed components, generic components, event handlers, forms and refs, React 19 features (Actions, Server Components, `use()`), custom hooks, and router typing. Not for non-React TypeScript or vanilla-JS React.

## React 19, the breaking parts

- `forwardRef` is deprecated — `ref` is a regular prop: `type ButtonProps = { ref?: React.Ref<HTMLButtonElement> } & React.ComponentPropsWithoutRef<'button'>`
- Actions and `useActionState` replace hand-rolled pending/error state on forms.
- `use()` reads a promise or context during render, inside a Suspense boundary.

## Where the depth is

| Topic                       | File                              |
| --------------------------- | --------------------------------- |
| Full patterns, all topics   | `reference.md`                    |
| Hook typing                 | `references/hooks.md`             |
| Event handlers, forms, refs | `references/event-handlers.md`    |
| React 19 patterns           | `references/react-19-patterns.md` |
| TanStack Router             | `references/tanstack-router.md`   |
| React Router                | `references/react-router.md`      |
| Generic components          | `examples/generic-components.md`  |
| Server Components           | `examples/server-components.md`   |

Prefer `React.ComponentPropsWithoutRef<'element'>` over hand-written prop types, and let inference work — annotate the boundary, not every intermediate.

## Self-check

`tsc --noEmit` passes with no `any` introduced, and the component still refuses the wrong prop type when you deliberately pass one.
