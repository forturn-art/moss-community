import { CopyablePre } from './copyable-pre'
import type { Components } from 'react-markdown'

// All Markdown answer paths share the same message-local table scroll container.
export const markdownTableComponents: Components = {
  pre: props => <CopyablePre {...props}/>,
  table: ({ children }) => (
    <div className="markdown-table-scroll" tabIndex={0} role="region" aria-label="表格">
      <table>{children}</table>
    </div>
  ),
}
