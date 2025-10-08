"use client"

import React from "react";
import { events } from 'fetch-event-stream';
import { AgentMessage, AgentMessageRole, AgentMessageToolResultsContent, AgentMessageToolUseContent } from "./types";
import { appendTextToAssistantMessage } from "./functions/assistant/appendTextToAssistantMessage";
import { getEmptyAssistantMessage } from "./functions/assistant/getEmptyAssistantMessage";
import { appendAssistantMessageToMessagesList } from "./functions/assistant/appendAssistantMessageToMessagesList";
import { appendToolResponseToAssistantMessage } from "./functions/assistant/appendToolResponseToAssistantMessage";
import { toast } from "sonner";
import { appendFetchedTableToAssistantMessage } from "./functions/assistant/appendFetchedTableToAssistantMessage";
import { appendTableToAssistantMessage } from "./functions/assistant/appendTableToAssistantMessage";
import { appendChartToAssistantMessage } from "./functions/assistant/appendChartToAssistantMessage";
import { removeFetchedTableFromMessages } from "./functions/chat/removeFetchedTableFromMessages";
import shortUUID from "short-uuid";

export interface AgentApiQueryParams {
    backendUrl: string;
    backendToken: string;
}

export enum AgentApiState {
    IDLE = "idle",
    LOADING = "loading",
    STREAMING = "streaming",
    EXECUTING_SQL = "executing_sql",
    RUNNING_ANALYTICS = "running_analytics",
}

export function useAgentAPIQuery(params: AgentApiQueryParams) {
    const { backendUrl, backendToken } = params;

    const [agentState, setAgentState] = React.useState<AgentApiState>(AgentApiState.IDLE);
    const [messages, setMessages] = React.useState<AgentMessage[]>([]);
    const [latestAssistantMessageId, setLatestAssistantMessageId] = React.useState<string | null>(null);
    const [currentUsername] = React.useState<string | null>(null);

    const handleNewMessage = React.useCallback(async (input: string) => {
        if (!backendToken) {
            toast.error("Authorization failed: Token is not defined");
            return;
        }

        const newMessages = structuredClone(messages);

        const latestUserMessageId = shortUUID.generate();

        newMessages.push({
            id: latestUserMessageId,
            role: AgentMessageRole.USER,
            content: [{ type: "text", text: input }],
        });

        setMessages(newMessages);

        setAgentState(AgentApiState.LOADING);
        const response = await fetch(
            `${backendUrl}/agent/run`,
            {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${backendToken}`,
                },
                body: JSON.stringify({ messages: removeFetchedTableFromMessages(newMessages) }),
            }
        );

        const latestAssistantMessageId = shortUUID.generate();
        setLatestAssistantMessageId(latestAssistantMessageId);
        const newAssistantMessage = getEmptyAssistantMessage(latestAssistantMessageId);

        const streamEvents = events(response);
        for await (const event of streamEvents) {
            if (event.data === "[DONE]") {
                setAgentState(AgentApiState.IDLE);
                return;
            }

            if (JSON.parse(event.data!).code) {
                toast.error(JSON.parse(event.data!).message);
                setAgentState(AgentApiState.IDLE);
                return;
            }

            const parsed = JSON.parse(event.data!);
            const delta = parsed?.delta;
            const content = delta?.content;
            if (!Array.isArray(content) || content.length === 0) {
                setAgentState(AgentApiState.IDLE);
                return;
            }
            const [textOrToolUseResponse, toolResultsResponse] = content;

            const { type, text } = textOrToolUseResponse;

            // normal text response
            if (type === "text" && text !== undefined) {
                appendTextToAssistantMessage(newAssistantMessage, text);
                setMessages(appendAssistantMessageToMessagesList(newAssistantMessage));
            } else if (type === "tool_use") {
                appendToolResponseToAssistantMessage(newAssistantMessage, textOrToolUseResponse);
                setMessages(appendAssistantMessageToMessagesList(newAssistantMessage));
            } else {
                console.warn("Unexpected response from agent API: ", event.data);
                toast.error("Unexpected response from agent API");
            }

            // search returns citations first then text after. A bit of buffer time in between
            // making sure the state transitions smoothly
            if ((textOrToolUseResponse as AgentMessageToolUseContent).tool_use?.name !== "search1") {
                setAgentState(AgentApiState.STREAMING);
            }
        }
        setAgentState(AgentApiState.IDLE);
    }, [backendToken, messages, backendUrl]);

    return {
        agentState,
        messages,
        handleNewMessage,
        latestAssistantMessageId,
        currentUsername,
    };
}