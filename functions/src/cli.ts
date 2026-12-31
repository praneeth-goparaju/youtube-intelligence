#!/usr/bin/env npx tsx
/**
 * CLI for running recommendations locally.
 *
 * Usage: npx tsx src/cli.ts --topic "Biryani" --type recipe
 */

import { cert, getApps, initializeApp } from 'firebase-admin/app';
import * as fs from 'fs';
import * as path from 'path';
import type { RecommendationRequest } from './types';
import { RecommendationEngine } from './engine';
import {
  sanitizeInput,
  resolveContentType,
  MAX_TOPIC_LENGTH,
  MAX_ANGLE_LENGTH,
  MAX_AUDIENCE_LENGTH,
} from './recommendation-core';
import { formatRecommendation, formatIdeas } from './formatter';
import { generateThumbnails } from './thumbnail-gen';

function loadEnv(): void {
  const envPaths = [
    path.join(__dirname, '../../.env'),
    path.join(__dirname, '../../../.env'),
    path.join(process.cwd(), '.env'),
  ];

  for (const envPath of envPaths) {
    if (fs.existsSync(envPath)) {
      const content = fs.readFileSync(envPath, 'utf-8');
      for (const line of content.split('\n')) {
        const trimmed = line.trim();
        if (trimmed && !trimmed.startsWith('#')) {
          const [key, ...valueParts] = trimmed.split('=');
          const value = valueParts.join('=').replace(/^["']|["']$/g, '');
          if (key && value && !process.env[key]) {
            process.env[key] = value;
          }
        }
      }
      break;
    }
  }
}

loadEnv();

function initFirebase(): void {
  if (getApps().length === 0) {
    const projectId = process.env.FIREBASE_PROJECT_ID;
    const clientEmail = process.env.FIREBASE_CLIENT_EMAIL;
    const privateKey = process.env.FIREBASE_PRIVATE_KEY?.replace(/\\n/g, '\n');

    if (!projectId || !clientEmail || !privateKey) {
      console.warn('Firebase credentials not found. Running without insights data.');
      console.warn('Set FIREBASE_PROJECT_ID, FIREBASE_CLIENT_EMAIL, and FIREBASE_PRIVATE_KEY in .env');
      initializeApp({ projectId: projectId || 'offline-mode' });
    } else {
      initializeApp({
        credential: cert({
          projectId,
          clientEmail,
          privateKey,
        }),
      });
    }
  }
}

interface CLIArgs extends RecommendationRequest {
  output?: string;
  help?: boolean;
  noThumbnail?: boolean;
  ideas?: boolean;
}

function parseArgs(): CLIArgs {
  const args = process.argv.slice(2);
  const result: CLIArgs = {
    topic: '',
  };

  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    const nextArg = args[i + 1];

    switch (arg) {
      case '--topic':
      case '-t':
        result.topic = nextArg || '';
        i++;
        break;
      case '--type':
        result.type = resolveContentType(nextArg);
        i++;
        break;
      case '--angle':
      case '-a':
        result.angle = nextArg;
        i++;
        break;
      case '--audience':
        result.audience = nextArg;
        i++;
        break;
      case '--output':
      case '-o':
        result.output = nextArg;
        i++;
        break;
      case '--no-thumbnail':
        result.noThumbnail = true;
        break;
      case '--ideas':
      case '-i':
        result.ideas = true;
        break;
      case '--help':
      case '-h':
        result.help = true;
        break;
    }
  }

  return result;
}

function printHelp(): void {
  console.log(`
YouTube Intelligence - Recommendation CLI

Usage:
  npx tsx src/cli.ts --topic "Topic" [options]
  npx tsx src/cli.ts --ideas [--type recipe]

Options:
  --topic, -t      Video topic (required for recommendations)
  --type           Content type: recipe, vlog, tutorial, review, challenge (default: recipe)
  --angle, -a      Unique positioning angle
  --audience       Target audience (default: Telugu audience)
  --ideas, -i      Generate data-backed video ideas (no topic needed)
  --output, -o     Output file path (JSON)
  --no-thumbnail   Skip AI thumbnail generation
  --help, -h       Show this help message

Examples:
  npx tsx src/cli.ts --topic "Biryani" --type recipe
  npx tsx src/cli.ts --topic "Village Cooking" --type vlog --angle "Traditional methods"
  npx tsx src/cli.ts --topic "Phone Review" --type review --output recommendation.json
  npx tsx src/cli.ts --ideas
  npx tsx src/cli.ts --ideas --type recipe
  npx tsx src/cli.ts --ideas --output ideas.json

Environment Variables (in .env):
  GOOGLE_API_KEY          Gemini API key (required)
  FIREBASE_PROJECT_ID     Firebase project ID
  FIREBASE_CLIENT_EMAIL   Firebase service account email
  FIREBASE_PRIVATE_KEY    Firebase service account private key
`);
}

/** Say whether Gemini wrote the answer or the templates did, and from which insights. */
function printSource(metadata: { fallbackUsed: boolean; insightsVersion: string | null }): void {
  const insights = metadata.insightsVersion ? `insights from ${metadata.insightsVersion}` : 'no insights available';
  console.log(metadata.fallbackUsed ? `⚠ Used the templates (${insights})` : `✓ AI generation complete (${insights})`);
}

async function main(): Promise<void> {
  const args = parseArgs();

  if (args.help) {
    printHelp();
    process.exit(0);
  }

  initFirebase();
  const engine = new RecommendationEngine();

  if (args.ideas) {
    try {
      console.log(`\nGenerating video ideas${args.type ? ` for type: ${args.type}` : ''}...`);
      const response = await engine.generateIdeas(args.type);
      printSource(response.metadata);

      if (args.output) {
        fs.writeFileSync(args.output, JSON.stringify(response, null, 2));
        console.log(`\n✓ Ideas saved to: ${args.output}`);
      } else {
        console.log(formatIdeas(response));
      }
    } catch (error) {
      console.error('Error generating ideas:', error);
      process.exit(1);
    }
    return;
  }

  const topic = sanitizeInput(args.topic, MAX_TOPIC_LENGTH);
  if (!topic) {
    console.error('Error: --topic is required (or use --ideas)\n');
    printHelp();
    process.exit(1);
  }

  try {
    console.log(`\nGenerating recommendation for: "${topic}" (${args.type ?? 'recipe'})`);
    const recommendation = await engine.generateRecommendation({
      topic,
      type: args.type,
      angle: sanitizeInput(args.angle, MAX_ANGLE_LENGTH) || undefined,
      audience: sanitizeInput(args.audience, MAX_AUDIENCE_LENGTH) || undefined,
    });
    printSource(recommendation.metadata);

    if (args.output) {
      const output = JSON.stringify(recommendation, null, 2);
      fs.writeFileSync(args.output, output);
      console.log(`\n✓ Recommendation saved to: ${args.output}`);
    } else {
      let thumbnailPaths: string[] | undefined;
      if (!args.noThumbnail) {
        console.log('\nGenerating AI thumbnails...');
        try {
          thumbnailPaths = await generateThumbnails(recommendation.thumbnail);
          if (thumbnailPaths.length > 0) {
            console.log(`✓ Generated ${thumbnailPaths.length} thumbnail(s)`);
          }
        } catch (error) {
          console.warn('Thumbnail generation failed:', error instanceof Error ? error.message : error);
        }
      }

      console.log(formatRecommendation(recommendation, thumbnailPaths));
    }
  } catch (error) {
    console.error('Error generating recommendation:', error);
    process.exit(1);
  }
}

main();
