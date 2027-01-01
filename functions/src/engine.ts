import type {
  RecommendationRequest,
  RecommendationResponse,
  ContentType,
  Insights,
  IdeaGenerationResponse,
  VideoIdea,
} from './types';

import { getAllInsights } from './firebase';
import { generateWithGemini } from './gemini';
import { parseIdeas } from './response-validation';
import { GEMINI_MODEL } from './gemini-client';
import {
  buildContext,
  buildPrompt,
  buildIdeasContext,
  buildIdeasPrompt,
  generateIdeasFromTemplates,
  validateAndFillResponse,
  generateFromTemplates,
  getPostingRecommendation,
} from './recommendation-core';

export class RecommendationEngine {
  private insights: Insights = {};
  private insightsVersion: string | null = null;

  private async loadInsights(): Promise<boolean> {
    this.insights = await getAllInsights();
    this.insightsVersion = this.insights.thumbnails?.generatedAt || null;
    return Object.keys(this.insights).length > 0;
  }

  async generateRecommendation(request: RecommendationRequest): Promise<RecommendationResponse> {
    const { topic, type = 'recipe', angle, audience = 'Telugu audience' } = request;

    const hasInsightsData = await this.loadInsights();

    let recommendation: RecommendationResponse;
    let fallbackUsed = false;

    try {
      if (hasInsightsData) {
        recommendation = await this.generateWithAI(topic, type, angle, audience);
      } else {
        console.log('No insights available, using template-based generation');
        recommendation = generateFromTemplates(topic, type, angle, audience, this.insights, this.insightsVersion);
        fallbackUsed = true;
      }
    } catch (error) {
      console.error('AI generation failed, falling back to templates:', error);
      recommendation = generateFromTemplates(topic, type, angle, audience, this.insights, this.insightsVersion);
      fallbackUsed = true;
    }

    recommendation.posting = getPostingRecommendation(this.insights);

    recommendation.metadata = {
      ...recommendation.metadata,
      generatedAt: new Date().toISOString(),
      modelUsed: fallbackUsed ? 'template' : GEMINI_MODEL,
      insightsVersion: this.insightsVersion,
      fallbackUsed,
    };

    return recommendation;
  }

  async generateIdeas(type?: ContentType): Promise<IdeaGenerationResponse> {
    const hasInsightsData = await this.loadInsights();

    let ideas: VideoIdea[];
    let fallbackUsed = false;

    try {
      if (hasInsightsData) {
        const context = buildIdeasContext(this.insights);
        const prompt = buildIdeasPrompt(type, context);
        const responseText = await generateWithGemini(prompt);
        ideas = parseIdeas(JSON.parse(responseText), type);
      } else {
        ideas = generateIdeasFromTemplates(type, this.insights);
        fallbackUsed = true;
      }
    } catch (error) {
      console.error('AI idea generation failed, falling back to templates:', error);
      ideas = generateIdeasFromTemplates(type, this.insights);
      fallbackUsed = true;
    }

    return {
      ideas,
      metadata: {
        generatedAt: new Date().toISOString(),
        modelUsed: fallbackUsed ? 'template' : GEMINI_MODEL,
        insightsVersion: this.insightsVersion,
        fallbackUsed,
      },
    };
  }

  private async generateWithAI(
    topic: string,
    type: ContentType,
    angle: string | undefined,
    audience: string
  ): Promise<RecommendationResponse> {
    const context = buildContext(this.insights);
    const prompt = buildPrompt(topic, type, angle, audience, context);

    const responseText = await generateWithGemini(prompt);

    try {
      const parsed = JSON.parse(responseText);
      return validateAndFillResponse(parsed, topic, type, this.insights, this.insightsVersion, GEMINI_MODEL, angle);
    } catch (error) {
      console.error('Failed to parse AI response:', error);
      throw new Error(`Invalid AI response format: ${error instanceof Error ? error.message : error}`);
    }
  }
}
