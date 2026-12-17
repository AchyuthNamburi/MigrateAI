# 0003. Introduce a checkpointed agent workflow and adapter registry

Status **Accepted for the local repository preview**

Discovery selects a registered adapter after reading a checked source snapshot. The migration node generates a scoped proposal using the adapter. The review node can rank checklist items using an optional cloud model. LangGraph pauses at an interrupt with an exact plan digest. Approval resumes static verification, which regenerates the proposed edits against the pinned snapshot and builds the ZIP. The model receives bounded metadata and has no tool or mutation interface. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [OpenRouter structured outputs](https://openrouter.ai/docs/features/structured-outputs).

SQLite remains the default for single-user business records and checkpoints. PostgreSQL is available for both application storage and checkpoints. A disposable PostgreSQL instance verified recovery through approval and ZIP download after reopening the job service. If the graph finishes before the application saves its ZIP, a retry rebuilds the same output from the approved snapshot without calling the reviewer again. Old local plans can still use their stored approval rules.

Register all planned paths, and expose Pydantic and React as static previews. The React adapter pins React and React DOM to the verified matching 19.3.1 release. It updates explicit numeric 18-series dependencies and uses Tree-sitter to identify a narrow `ReactDOM.render` entry-point pattern. Workspaces, lockfiles, server frameworks, and dependency overrides have separate migration requirements. [React 19 upgrade guide](https://react.dev/blog/2024/04/25/react-19-upgrade-guide), [React 19.3.1 release](https://github.com/facebook/react/releases/tag/v19.3.1).

Production artifact storage, distributed work delivery, private GitHub authorization, and execution of imported repositories remain independent production gates. The OpenRouter reviewer is disabled unless configured and explicitly requested on a job. The dashboard labels both adapters as static previews.
