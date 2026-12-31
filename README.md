# ProcureAI – Autonomous Procurement Intelligence Platform

ProcureAI is an AI-powered multi-agent procurement intelligence platform designed to streamline and automate enterprise procurement workflows. Built using Python, FastAPI, LangGraph, and Retrieval-Augmented Generation (RAG), the platform leverages specialized AI agents to analyse vendor quotations, retrieve historical procurement information, evaluate supplier performance, generate purchasing recommendations, and assist with vendor negotiations.

Unlike traditional AI chatbots, ProcureAI uses a stateful, tool-driven agent architecture where specialized agents collaborate to execute complex procurement tasks, interact with databases and external tools, and make evidence-backed recommendations.

## Key Features

- **Multi-Agent Orchestration:** Uses LangGraph to coordinate specialized agents through stateful workflows and conditional execution.
- **Intelligent Document Processing:** Extracts and structures procurement information from PDF and Excel vendor quotations.
- **RAG-Based Knowledge Retrieval:** Retrieves relevant procurement policies, historical purchase records, and vendor information using semantic search.
- **Automated Vendor Evaluation:** Compares vendors based on pricing, delivery timelines, warranty, historical performance, and compliance using configurable weighted scoring.
- **AI-Powered Negotiation Assistance:** Generates vendor-specific negotiation strategies and professional negotiation email drafts.
- **Human-in-the-Loop Approval:** Incorporates human review and approval checkpoints before executing sensitive procurement actions.
- **Evidence-Based Recommendations:** Provides transparent vendor comparisons, scoring breakdowns, and supporting information.
- **Backend API Integration:** Exposes procurement operations through RESTful APIs using FastAPI.
- **Workflow Reliability:** Supports structured error handling, retry mechanisms, workflow checkpoints, and execution tracking.
- **Agent Observability:** Integrates agent tracing and execution monitoring to inspect workflow behaviour and troubleshoot failures.

## Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python |
| Backend | FastAPI |
| Agent Framework | LangGraph |
| LLM | Gemini / OpenAI |
| Data Validation | Pydantic |
| Relational Database | PostgreSQL |
| Vector Database | ChromaDB |
| Embeddings | Sentence Transformers |
| Document Processing | PyMuPDF, OpenPyXL |
| Frontend | Streamlit |
| Monitoring | LangSmith |
| Deployment | Docker |

## System Architecture

The platform follows a modular multi-agent architecture consisting of the following specialized agents:

1. **Document Analysis Agent:** Extracts and validates structured information from vendor quotations.
2. **Research Agent:** Retrieves relevant vendor history, procurement policies, and historical purchasing information using RAG.
3. **Vendor Evaluation Agent:** Performs comparative analysis and calculates vendor scores using deterministic business rules.
4. **Negotiation Agent:** Develops negotiation strategies and generates context-aware vendor communication drafts.
5. **Review Agent:** Validates recommendations, checks supporting evidence, and identifies inconsistencies.

A central LangGraph orchestrator manages agent execution, shared workflow state, conditional routing, and human approval checkpoints.

## Example Use Case

A procurement manager uploads multiple vendor quotations for purchasing 500 laptops and requests an evaluation based on pricing, delivery timelines, warranty coverage, and historical vendor performance.

ProcureAI processes the request by:

1. Extracting structured information from uploaded quotations.
2. Retrieving relevant vendor history and procurement policies.
3. Comparing quotations and calculating weighted vendor scores.
4. Identifying the most suitable supplier based on the evaluation criteria.
5. Generating a negotiation strategy and email draft.
6. Requesting human approval before proceeding with sensitive actions.
7. Generating a comprehensive procurement analysis report.

## Project Objective

The primary objective of ProcureAI is to demonstrate how agentic AI, RAG, structured tool calling, and backend engineering can be combined to build reliable, scalable, and business-oriented AI applications.

The project focuses on practical implementation of multi-agent orchestration, intelligent document processing, enterprise data integration, workflow automation, human oversight, and production-oriented AI system design.

---

**Project Status:** Under Development

**Author:** Prashant Pratap Singh
