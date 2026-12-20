import Markdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { memo } from "react"

export const ChatMarkdown = memo(function ChatMarkdown({ text }: { text: string }) {
  return (
    <div className="studio-chat-markdown">
      <Markdown
        skipHtml
        remarkPlugins={[remarkGfm]}
        components={{
          pre: ({ children }) => <pre className="motion-chat-code">{children}</pre>,
          img: ({ alt }) => alt ? <span>{alt}</span> : null,
          table: ({ children }) => <div className="studio-chat-table"><table>{children}</table></div>,
        }}
      >
        {text}
      </Markdown>
    </div>
  )
})
