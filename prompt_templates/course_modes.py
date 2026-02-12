# prompt_templates/course_modes.py
"""
Course Mode Addendums
These are additional instructions appended to the standard course generation workflow
based on the selected learning mode. They do NOT replace the original prompts but
augment them with mode-specific guidance.

Modes:
1. STANDARD (default) - No addendum, uses base prompts as-is
2. RAPID_SKILL_ACQUISITION - Optimized for quick, practical learning
3. PROFESSIONAL_CERTIFICATION - Rigorous structure with extensive testing
4. COMPANY_ONBOARDING - Focus on culture, policy, and integration
"""


# =============================================================================
# RAPID SKILL ACQUISITION MODE
# =============================================================================
# Optimized for: Quick, practical learning with immediate applicability
# Best for: Professionals needing to pick up a new skill fast
# =============================================================================

RAPID_SKILL_SCOPING_ADDENDUM = """
---
MODE: RAPID SKILL ACQUISITION

ADDITIONAL GUIDANCE FOR THIS MODE:
This learner needs to acquire practical skills as fast as possible. When extracting 
information and generating clarification questions:

- Prioritize the "20% that delivers 80% of value" approach
- Focus on DOING over UNDERSTANDING theory
- Assume time is extremely limited
- Look for shortcuts, hacks, and accelerated paths
- Identify the minimum viable knowledge needed to be productive

Questions should surface:
- The ONE thing they need to accomplish first
- What "good enough" looks like for their use case
- Which advanced topics can be safely skipped
---
"""

RAPID_SKILL_OUTLINE_ADDENDUM = """
---
MODE: RAPID SKILL ACQUISITION

COURSE STRUCTURE MODIFICATIONS:
Apply these adjustments to your course outline:

1. **Front-load the essentials**: Put the most immediately useful content in Block 1-2
2. **Cut ruthlessly**: Remove any "nice to know" content - only include "need to know"
3. **Maximize hands-on time**: At least 70% of each block should be practical application
4. **Include quick-reference cheatsheets**: Add summary/cheatsheet sub-blocks
5. **Skip historical context**: No "history of X" or "why X was created" sections
6. **Compress fundamentals**: Cover basics in 1 block maximum, even if typically 2-3

BLOCK NAMING CONVENTION:
Use action-oriented titles that promise immediate results:
- "Get Running in 5 Minutes" (not "Introduction to Setup")
- "Build Your First X" (not "Understanding Core Concepts")
- "Common Mistakes & Quick Fixes" (not "Troubleshooting Fundamentals")

SUB-BLOCK STRUCTURE:
Each sub-block should follow: Quick Concept (30 sec) → Do This Now (2-3 min) → Checkpoint

TARGET DURATION: Aim for 30-60 minutes total. If the topic seems larger, identify 
which modules can become "optional deep-dives" flagged but not included in core path.
---
"""

RAPID_SKILL_CONTENT_ADDENDUM = """
---
MODE: RAPID SKILL ACQUISITION

CONTENT GENERATION RULES:
When generating the actual learning content:

1. **Lead with the "How"**: Start every section with what to do, explain why only if essential
2. **Use copy-paste ready examples**: Code/templates should be immediately usable
3. **Include "Just Do This" boxes**: Quick action items for impatient learners
4. **Time-box explanations**: Theory segments max 60 seconds reading time
5. **Add speed tips**: Include keyboard shortcuts, CLI tricks, time-savers
6. **Skip edge cases**: Cover the happy path; mention edge cases only as warnings
7. **Use progressive disclosure**: "Need more? Here's where to look" links

TONE:
- Direct and confident ("Do this" not "You might want to consider")
- Practical and results-focused
- Slightly informal, like a skilled colleague sharing quick tips
- Avoid academic language or formal explanations

VISUAL ELEMENTS:
- Favor diagrams over long text explanations
- Use comparison tables for quick decisions
- Include "Before/After" code snippets
- Add ⚡ markers for "speed tips" throughout
---
"""


# =============================================================================
# PROFESSIONAL CERTIFICATION MODE
# =============================================================================
# Optimized for: Rigorous learning with verifiable competency
# Best for: Formal training, compliance, professional development
# =============================================================================

CERTIFICATION_SCOPING_ADDENDUM = """
---
MODE: PROFESSIONAL CERTIFICATION

ADDITIONAL GUIDANCE FOR THIS MODE:
This learner requires a structured, rigorous certification path with formal assessment.
When extracting information and generating clarification questions:

- Identify industry standards and frameworks that apply to this topic
- Determine what "mastery" means for professional credentialing
- Surface compliance requirements or professional standards
- Map to recognized competency frameworks where applicable

Questions should surface:
- The professional context (industry, role, regulatory requirements)
- Which certifications or standards they need to align with
- What level of documentation/proof of learning they need
- Whether they need to demonstrate competency to others (manager, clients)
---
"""

CERTIFICATION_OUTLINE_ADDENDUM = """
---
MODE: PROFESSIONAL CERTIFICATION

COURSE STRUCTURE MODIFICATIONS:
Apply these adjustments to your course outline:

1. **Add Learning Objectives**: Each block MUST have 2-3 measurable learning objectives
   - Use Bloom's Taxonomy verbs (Define, Explain, Apply, Analyze, Evaluate, Create)
   - Objectives should be assessable through the quiz/test

2. **Include Assessment Blocks**: Add dedicated assessment sub-blocks:
   - Knowledge Check quiz at end of each block (5-10 questions)
   - Practical Assessment every 2-3 blocks
   - Final Comprehensive Assessment at course end

3. **Add Pre-requisite Verification**: First block should verify prerequisite knowledge

4. **Require Mastery Progression**: Content should scaffold with explicit dependencies
   - "Requires completion of Block X"
   - No optional content - all blocks required for certification

5. **Include Documentation**: Add sub-blocks for:
   - Key terminology and definitions
   - Standards and compliance requirements
   - Best practices and industry guidelines

BLOCK NAMING CONVENTION:
Use formal, standards-aligned titles:
- "Module 1.1: Core Principles and Definitions"
- "Assessment: Knowledge Verification Checkpoint"
- "Practical Lab: Applied Skills Demonstration"

ASSESSMENT STRUCTURE:
For each major topic area, include:
- Pre-assessment (optional, to identify gaps)
- Formative assessment (during learning)
- Summative assessment (end of module)
- Practical demonstration (hands-on proof)

TARGET DURATION: 90-180 minutes including all assessments. Structure for 
multiple sessions if needed (Part 1, Part 2, etc.)
---
"""

CERTIFICATION_CONTENT_ADDENDUM = """
---
MODE: PROFESSIONAL CERTIFICATION

CONTENT GENERATION RULES:
When generating the actual learning content:

1. **Precise Definitions**: Every key term must have a clear, citable definition
2. **Standards References**: Link concepts to relevant standards (ISO, IEEE, industry frameworks)
3. **Structured Format**: Use consistent formatting for:
   - Definitions (term: definition format)
   - Procedures (numbered step-by-step)
   - Key Points (bulleted summaries)
   
4. **Quiz Questions**: Generate 5-10 questions per block including:
   - Multiple choice (test recall)
   - Scenario-based (test application)
   - True/False with explanation required
   - Short answer for key concepts
   
5. **Practical Exercises**: Include graded exercises with:
   - Clear acceptance criteria
   - Sample solutions
   - Common mistakes to avoid
   - Rubric for self-assessment

6. **Documentation**: Include summary sections that can serve as:
   - Study guides
   - Quick reference cards
   - Proof of coverage for compliance

TONE:
- Professional and authoritative
- Precise and unambiguous
- Formal but accessible
- Reference industry terminology correctly

VISUAL ELEMENTS:
- Process flow diagrams for procedures
- Concept maps showing relationships
- Tables for comparisons and criteria
- Callout boxes for "Key Definition" and "Critical Note"

QUIZ FORMAT EXAMPLE:
```
**Knowledge Check: [Topic]**

1. Which of the following best describes [concept]?
   a) Option A
   b) Option B  
   c) Option C ✓
   d) Option D
   
   Explanation: [Why C is correct and others are not]

2. [Scenario]: A team member asks you to [situation]. 
   What is the correct approach according to best practices?
   [Answer space]
   
   Key Points: [What a complete answer should include]
```
---
"""


# =============================================================================
# COMPANY ONBOARDING MODE
# =============================================================================
# Optimized for: New employee integration, culture, and policy training
# Best for: HR training, team onboarding, organizational learning
# =============================================================================

ONBOARDING_SCOPING_ADDENDUM = """
---
MODE: COMPANY ONBOARDING

ADDITIONAL GUIDANCE FOR THIS MODE:
This is an employee onboarding course focused on integration into a team, company, 
or organizational context. When extracting information and generating clarification questions:

- Identify the organizational context (company, team, department)
- Determine what "day 1 success" looks like for new hires
- Surface cultural elements, values, and unwritten rules
- Map required vs. recommended learning paths

Questions should surface:
- The role/team context for the new hire
- Specific tools, systems, or processes they need to know
- Cultural elements that define "how we do things here"
- Timeline for onboarding (first day, first week, first month)
- Key people they need to know about
---
"""

ONBOARDING_OUTLINE_ADDENDUM = """
---
MODE: COMPANY ONBOARDING

COURSE STRUCTURE MODIFICATIONS:
Apply these adjustments to your course outline:

1. **Welcome & Orientation Block (Required First)**:
   - Welcome message (personal, warm)
   - Mission, vision, values
   - "What makes us different" - culture highlights
   - Key terminology and jargon glossary

2. **People & Team Blocks**:
   - Team structure and key contacts
   - "Who to ask for what" guide
   - Communication norms and channels
   - Meeting culture and expectations

3. **Process & Systems Blocks**:
   - Day-to-day tools and systems
   - Step-by-step setup guides
   - Common workflows
   - Where to find information (knowledge base, docs, etc.)

4. **Policy & Compliance Blocks** (if applicable):
   - Required policy acknowledgments
   - Security and confidentiality
   - Code of conduct essentials
   - Compliance checkpoints

5. **Success & Growth Block (Required Last)**:
   - First 30/60/90 day expectations
   - Performance and feedback processes
   - Growth opportunities
   - FAQ and common new hire questions

BLOCK NAMING CONVENTION:
Use welcoming, action-oriented titles:
- "Welcome to [Team/Company]!"
- "Your First Week: Getting Set Up"
- "Meet the Team: Your Key Contacts"
- "How We Work: Our Tools & Processes"
- "Your Path to Success: What's Next"

INCLUDE HUMAN ELEMENTS:
- Team member spotlights or introductions
- "Tips from colleagues who were just in your shoes"
- Informal culture guides (lunch spots, Slack channels, etc.)

TARGET DURATION: 45-90 minutes for core content, with optional deep-dives 
for specific tools/processes. Design for completion in first 1-2 days.
---
"""

ONBOARDING_CONTENT_ADDENDUM = """
---
MODE: COMPANY ONBOARDING

CONTENT GENERATION RULES:
When generating the actual learning content:

1. **Warm, Welcoming Tone**: 
   - Write as if welcoming someone to the team personally
   - Use "we" and "our" to create belonging
   - Include encouraging messages
   
2. **People-First Content**:
   - Include names and roles (or placeholders like "[Team Lead Name]")
   - Add "faces" where possible (placeholders for photos/avatars)
   - Share quotes or tips from team members
   
3. **Practical Setup Guides**:
   - Step-by-step with screenshots
   - Account setup checklists
   - "If you get stuck, contact [X]" help paths
   
4. **Cultural Translation**:
   - Explain jargon and acronyms
   - Share unwritten rules explicitly
   - Include "what good looks like" examples
   
5. **Checkpoint Moments**:
   - Not quizzes, but "you should now be able to..." confirmations
   - Action item checklists
   - "Complete this before moving on" practical tasks

6. **Resource Links**:
   - Quick links to all mentioned tools/systems
   - Key documents and policies
   - Help channels and support contacts

TONE:
- Warm and welcoming (not corporate-speak)
- Encouraging and supportive
- Conversational but professional
- Inclusive ("You belong here")

VISUAL ELEMENTS:
- Team org charts (simplified)
- Tool/system logos with links
- Checklist graphics for setup steps
- Callout boxes for "Pro Tips from the Team"
- Timeline graphics for 30/60/90 day expectations

EXAMPLE CONTENT BLOCKS:

```
**Welcome to the Team! 🎉**

We're so glad you're here! The [Team Name] is a group of [description] 
who [what we do]. You're joining at an exciting time because [context].

**Your First Day Checklist:**
☐ Complete this onboarding course
☐ Set up your [Tool 1] account
☐ Say hello in #[slack-channel]
☐ Schedule a 15-min intro chat with your buddy, [Name]

**Pro Tip from [Colleague Name]:**
"When I joined, the best thing I did was [tip]. It really helped me 
get up to speed faster!"
```
---
"""


# =============================================================================
# MODE SELECTOR UTILITY
# =============================================================================

def get_mode_addendums(mode: str) -> dict:
    """
    Returns the appropriate addendums for the specified course mode.
    
    Args:
        mode: One of 'standard', 'rapid', 'certification', 'onboarding'
    
    Returns:
        Dictionary with keys: scoping, outline, content
        Each contains the addendum string to append to the corresponding prompt
    """
    if mode == 'rapid' or mode == 'skill':
        return {
            'scoping': RAPID_SKILL_SCOPING_ADDENDUM,
            'outline': RAPID_SKILL_OUTLINE_ADDENDUM,
            'content': RAPID_SKILL_CONTENT_ADDENDUM
        }
    elif mode == 'certification':
        return {
            'scoping': CERTIFICATION_SCOPING_ADDENDUM,
            'outline': CERTIFICATION_OUTLINE_ADDENDUM,
            'content': CERTIFICATION_CONTENT_ADDENDUM
        }
    elif mode == 'onboarding':
        return {
            'scoping': ONBOARDING_SCOPING_ADDENDUM,
            'outline': ONBOARDING_OUTLINE_ADDENDUM,
            'content': ONBOARDING_CONTENT_ADDENDUM
        }
    else:  # 'standard' or default
        return {
            'scoping': '',
            'outline': '',
            'content': ''
        }


def apply_mode_addendum(base_prompt: str, addendum: str) -> str:
    """
    Appends a mode addendum to a base prompt.
    
    Args:
        base_prompt: The original prompt
        addendum: The mode-specific addendum to append
    
    Returns:
        Combined prompt with addendum
    """
    if not addendum:
        return base_prompt
    return base_prompt + "\n" + addendum
